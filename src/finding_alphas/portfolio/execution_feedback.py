"""Observed cost feedback with availability dates and paper/market separation."""
from collections import Counter
from datetime import datetime

import numpy as np

from finding_alphas.research.quant_neural import seeded_cpu_model


def execution_cost_feedback(events, *, as_of):
    observations=[];skipped=Counter()
    for event in events:
        at=event["at"] if isinstance(event["at"],datetime) else datetime.fromisoformat(event["at"])
        if at>as_of:continue
        payload=event.get("payload") or {}
        if event.get("kind") not in {"BUY","SELL"}:continue
        quote=payload.get("quote") or {};fx=payload.get("fx") or {}
        try:
            quoted=float(quote["price"])*float(fx["eur_per_unit"])
            filled=float(payload["fill_eur"]);quantity=float(payload["quantity"])
            fee=float(payload["fees_cents"])/100
            stamp=datetime.fromisoformat(quote["observed_at"])
        except (ValueError,KeyError,TypeError):
            skipped["UNDOCUMENTED_EXECUTION"]+=1;continue
        if (not np.isfinite([quoted,filled,quantity,fee]).all() or min(quoted,filled,quantity)<=0
                or stamp.tzinfo is None or not -90<=(at-stamp).total_seconds()<=1500):
            skipped["UNVERIFIED_QUOTE_OR_FILL"]+=1;continue
        side=1 if event["kind"]=="BUY" else -1
        shortfall=side*(filled/quoted-1)+fee/(quantity*quoted)
        observations.append(dict(at=at.isoformat(),symbol=event["symbol"],shortfall=float(shortfall),
            basis="PAPER" if payload.get("execution")=="AUTONOMOUS_PAPER" else "UNVERIFIED_EXECUTION_SOURCE"))
    paper=[o for o in observations if o["basis"]=="PAPER"]
    enough=len(paper)>=20 and len({o["at"][:10] for o in paper})>=5
    # A conservative round-trip reference; no claim that simulated fills reveal
    # genuine market impact or unobserved passive-order counterfactuals.
    estimate=max(.004,2*float(np.quantile([o["shortfall"] for o in paper],.9))) if enough else .004
    return dict(version="dated-execution-cost-1",status="PAPER_COST_REFERENCE" if enough else "INSUFFICIENT_DOCUMENTED_FILLS",
        available_at=as_of.isoformat(),observations=len(paper),roundtrip_fraction=estimate,
        real_market_impact_verified=False,skipped=dict(skipped),
        execution_rl_status="LOGGED_ORDER_STATES_ACTIONS_AND_PROPENSITIES_REQUIRED",
        interpretation="Costes observados del simulador, separados de impacto real; solo usa operaciones disponibles en la fecha de entrenamiento")


def train_execution_dqn(transitions, *, epochs=4,seed=43):
    """Fit a shadow execution controller from explicitly logged action transitions."""
    if len(transitions)<500:
        return dict(status="INSUFFICIENT_LOGGED_EXECUTION_TRANSITIONS",required=500,observations=len(transitions))
    required={"state","next_state","action","implementation_shortfall","done","at","propensity"}
    if any(not required<=set(t) or not 0<float(t["propensity"])<=1 for t in transitions):
        return dict(status="EXECUTION_LOG_PROVENANCE_OR_PROPENSITY_MISSING")
    if not 1<=epochs<=10:raise ValueError("Presupuesto de control de ejecución inválido.")
    import torch
    ordered=sorted(transitions,key=lambda t:t["at"])
    states=np.asarray([t["state"] for t in ordered],dtype=np.float32)
    next_states=np.asarray([t["next_state"] for t in ordered],dtype=np.float32)
    actions=np.asarray([t["action"] for t in ordered],dtype=int)
    rewards=-np.asarray([t["implementation_shortfall"] for t in ordered],dtype=np.float32)
    done=np.asarray([t["done"] for t in ordered],dtype=np.float32)
    if states.ndim!=2 or next_states.shape!=states.shape or not np.isfinite(states).all() or not np.isfinite(next_states).all() or not np.isfinite(rewards).all() or not np.isin(actions,[0,1,2]).all():
        return dict(status="INVALID_LOGGED_EXECUTION_TRANSITIONS")
    boundary=int(.7*len(states));center=states[:boundary].mean(axis=0);scale=np.maximum(1e-6,states[:boundary].std(axis=0))
    x=torch.from_numpy(np.clip((states-center)/scale,-6,6));nx=torch.from_numpy(np.clip((next_states-center)/scale,-6,6))
    nn=torch.nn
    def network():return nn.Sequential(nn.Linear(states.shape[1],24),nn.ReLU(),nn.Linear(24,3))
    model,target=seeded_cpu_model(torch, lambda: (network(), network()), seed)
    target.load_state_dict(model.state_dict())
    optimizer=torch.optim.Adam(model.parameters(),lr=.001)
    for epoch in range(epochs):
        for start in range(0,boundary,64):
            stop=min(start+64,boundary);indices=slice(start,stop)
            actual=model(x[indices]).gather(1,torch.tensor(actions[indices])[:,None]).squeeze(1)
            with torch.no_grad():
                future=target(nx[indices]).max(dim=1).values
                expected=torch.from_numpy(rewards[indices])+.95*future*(1-torch.from_numpy(done[indices]))
            loss=nn.functional.smooth_l1_loss(actual,expected)
            optimizer.zero_grad();loss.backward();nn.utils.clip_grad_norm_(model.parameters(),1.);optimizer.step()
        target.load_state_dict(model.state_dict())
    return dict(status="SHADOW_EXECUTION_CONTROLLER",actions=["PASSIVE","BALANCED","URGENT"],
        trained_through=ordered[boundary-1]["at"],heldout_from=ordered[boundary]["at"],
        artifact={k:v.detach().cpu().numpy().tolist() for k,v in model.state_dict().items()},
        operational=False,
        interpretation="DQN offline sobre transiciones registradas; las acciones no observadas siguen sin evaluación causal identificada. No enruta órdenes.")


def execution_actor(torch,features):
    nn=torch.nn
    class ActorCritic(nn.Module):
        def __init__(self):
            super().__init__();self.shared=nn.Sequential(nn.Linear(features,24),nn.Tanh())
            self.actor=nn.Linear(24,3);self.critic=nn.Linear(24,1)
        def forward(self,x):
            latent=self.shared(x)
            return self.actor(latent),self.critic(latent).squeeze(-1)
    return ActorCritic()


def train_execution_ppo(rollout, *, epochs=4,seed=53):
    """Clipped PPO on genuine rollouts from the supplied paper execution policy."""
    rows=rollout.get("transitions",[]) if rollout else []
    if not rollout or rollout.get("provenance")!="OWN_PAPER_EXECUTION_POLICY" or len(rows)<256:
        return dict(status="ON_POLICY_EXECUTION_ROLLOUTS_REQUIRED",observations=len(rows))
    if not 1<=epochs<=10:raise ValueError("Presupuesto PPO inválido.")
    import torch
    states=np.asarray([r["state"] for r in rows],dtype=np.float32)
    next_states=np.asarray([r["next_state"] for r in rows],dtype=np.float32)
    actions=np.asarray([r["action"] for r in rows],dtype=int)
    rewards=-np.asarray([r["implementation_shortfall"] for r in rows],dtype=np.float32)
    done=np.asarray([r["done"] for r in rows],dtype=np.float32)
    logged=np.asarray([r["old_log_probability"] for r in rows],dtype=np.float32)
    if (states.ndim!=2 or next_states.shape!=states.shape or not np.isfinite(states).all()
            or not np.isfinite(next_states).all() or not np.isfinite(rewards).all()
            or not np.isfinite(logged).all() or not np.isin(actions,[0,1,2]).all()):
        return dict(status="INVALID_PPO_ROLLOUT")
    model=seeded_cpu_model(torch, lambda: execution_actor(torch, states.shape[1]), seed)
    artifact=rollout.get("initial_policy_state")
    if artifact:
        model.load_state_dict({k:torch.tensor(v,dtype=torch.float32) for k,v in artifact.items()})
    x,nx=torch.from_numpy(states),torch.from_numpy(next_states)
    a=torch.tensor(actions);old_log=torch.from_numpy(logged)
    with torch.no_grad():
        logits,value=model(x);_,next_value=model(nx)
        current_log=torch.distributions.Categorical(logits=logits).log_prob(a)
        if float(torch.max(abs(current_log-old_log)))>1e-3:
            return dict(status="ROLLOUT_NOT_FROM_SUPPLIED_POLICY")
        temporal=torch.from_numpy(rewards)+.99*next_value*(1-torch.from_numpy(done))-value
        advantage=torch.zeros(len(rows));carry=0.
        for i in range(len(rows)-1,-1,-1):
            carry=temporal[i]+.99*.95*(1-float(done[i]))*carry;advantage[i]=carry
        target=advantage+value
        advantage=(advantage-advantage.mean())/(advantage.std()+1e-8)
    optimizer=torch.optim.Adam(model.parameters(),lr=.0003)
    for _ in range(epochs):
        logits,predicted_value=model(x)
        distribution=torch.distributions.Categorical(logits=logits)
        ratio=torch.exp(distribution.log_prob(a)-old_log)
        clipped=torch.clamp(ratio,.8,1.2)*advantage
        loss=-torch.minimum(ratio*advantage,clipped).mean()+.5*((predicted_value-target)**2).mean()-.01*distribution.entropy().mean()
        optimizer.zero_grad();loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),.5);optimizer.step()
    return dict(status="SHADOW_PPO_EXECUTION_CONTROLLER",observations=len(rows),epochs=epochs,
        actions=["PASSIVE","BALANCED","URGENT"],operational=False,
        artifact={k:v.detach().cpu().numpy().tolist() for k,v in model.state_dict().items()},
        interpretation="PPO clip con GAE sobre rollouts de la política inicial comprobada. Requiere un test posterior de ejecución antes de usarse.")
