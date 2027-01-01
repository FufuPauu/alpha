from copy import deepcopy
from datetime import date,datetime,timedelta,timezone
from uuid import uuid4

import numpy as np
import pytest

from finding_alphas.db import Jsonb,now
from finding_alphas.research.alpha_mining import causal_terminals,evaluate_formula,discover_formulas
from finding_alphas.research.mining_validation import cpcv_splits,orthogonalize,maximum_correlation,fit_convex_meta
from finding_alphas.portfolio.execution_feedback import execution_cost_feedback,train_execution_ppo,train_execution_dqn
from finding_alphas.portfolio.execution_router import ExecutionProposal,prepare_paper_order
from test_rebuild_integration import services,sample


def panel(length=440,assets=6):
    return 100*np.exp(np.cumsum(np.random.default_rng(71).normal(0,.01,(length,assets)),axis=0))


def test_every_feature_filter_preserves_its_prefix_when_future_prices_change():
    p=panel()
    first=causal_terminals(p[:300]);second=causal_terminals(p)
    for name,x in first["terminals"].items():
        np.testing.assert_allclose(x,second["terminals"][name][:300],equal_nan=True)
    assert all(row["fit_end_index"]<row["first_applied_index"] for row in second["factor_fit_audit"])
    assert first["factor_fit_audit"]==[r for r in second["factor_fit_audit"] if r["first_applied_index"]<300]


def test_formula_grammar_has_no_eval_and_protects_division_and_temporal_direction():
    values=np.arange(240*6,dtype=float).reshape(240,6)/100
    bank={"x":values,"zero":np.zeros_like(values)}
    divided=evaluate_formula(("div","x","zero"),bank)
    assert np.isfinite(divided).all() and not divided.any()
    mean=evaluate_formula(("mean5","x"),bank)
    assert np.isnan(mean[:4]).all() and mean[4]==pytest.approx(values[:5].mean(axis=0))
    with pytest.raises(ValueError):evaluate_formula(("exec","x"),bank)
    with pytest.raises(ValueError):evaluate_formula("__import__('os')",bank)


def test_gp_and_mcts_register_each_evaluated_expression_and_honor_the_budget():
    rng=np.random.default_rng(3)
    bank={"a":rng.normal(size=(240,6)),"b":rng.normal(size=(240,6))}
    target=np.roll(bank["a"],1,axis=0)*.01
    recorded=[]
    result=discover_formulas(bank,target,np.arange(40,150),budget=32,register=lambda identity,tree,method:recorded.append(identity))
    assert 0<result["evaluated"]<=32 and len(set(recorded))==result["evaluated"]
    assert sum(result["methods"].values())==result["evaluated"]


def test_cpcv_purges_the_complete_label_interval_and_embargoes_test_blocks():
    folds=cpcv_splits(np.arange(0,300),horizon=21,embargo=5)
    assert len(folds)==15
    for train,test in folds:
        for i in train:
            assert not np.any((i<=test+21)&(i+21>=test))
        groups=np.split(test,np.where(np.diff(test)>1)[0]+1)
        for group in groups:assert not any(group[-1]+21<i<=group[-1]+26 for i in train)


def test_orthogonal_projection_is_fitted_on_training_and_neutralizes_its_bases():
    rng=np.random.default_rng(5)
    factor=rng.normal(size=(200,8));other=rng.normal(size=(200,8))
    signal=2*factor+.2*other
    train=np.arange(100)
    first=orthogonalize(signal,[factor],train)
    changed=signal.copy();changed[100:]+=1000*factor[100:]
    second=orthogonalize(changed,[factor],train)
    assert first["coefficients"]==pytest.approx(second["coefficients"])
    assert maximum_correlation(first["signal"],[factor],train)<1e-5


def test_convex_meta_can_keep_cash_and_reject_a_costlier_signal():
    rng=np.random.default_rng(6)
    signal=rng.normal(size=(200,6))
    target=.05*signal+rng.normal(0,.001,signal.shape)
    result=fit_convex_meta([signal],target,np.arange(120),costs=[.001])
    assert result["status"]=="FITTED_RESEARCH_META" and 0<result["weights"][0]<=.5
    costlier=fit_convex_meta([signal],target,np.arange(120),costs=[1.])
    assert costlier["weights"][0]<result["weights"][0]
    assert np.mean((result["prediction"][150:]-target[150:])**2)<np.mean(target[150:]**2)


def test_cost_feedback_cannot_use_future_fills_to_choose_historical_formulas():
    start=datetime(2020,1,1,tzinfo=timezone.utc)
    events=[]
    for i in range(24):
        at=start+timedelta(days=i//4)
        events.append(dict(at=at,symbol="A",kind="BUY",payload=dict(execution="AUTONOMOUS_PAPER",quantity=10,
            fill_eur="100.1",fees_cents=100,quote=dict(price="100",observed_at=at.isoformat()),fx=dict(eur_per_unit="1"))))
    before=execution_cost_feedback(events,as_of=start+timedelta(days=6))
    future=deepcopy(events[0]);future["at"]=start+timedelta(days=30);future["payload"]["fees_cents"]=10000000
    assert execution_cost_feedback(events+[future],as_of=start+timedelta(days=6))==before
    assert before["status"]=="PAPER_COST_REFERENCE" and not before["real_market_impact_verified"]


def test_ppo_requires_own_policy_rollouts_and_detects_mismatched_behavior_probabilities():
    torch=pytest.importorskip("torch")
    from finding_alphas.portfolio.execution_feedback import execution_actor
    assert train_execution_ppo(None)["status"]=="ON_POLICY_EXECUTION_ROLLOUTS_REQUIRED"
    assert train_execution_dqn([])["status"]=="INSUFFICIENT_LOGGED_EXECUTION_TRANSITIONS"
    torch.manual_seed(53)
    model=execution_actor(torch,5)
    states=torch.randn(256,5)
    with torch.no_grad():
        logits,_=model(states);distribution=torch.distributions.Categorical(logits=logits)
        actions=distribution.sample();log_probability=distribution.log_prob(actions)
    rows=[dict(state=states[i].tolist(),next_state=states[min(i+1,255)].tolist(),action=int(actions[i]),
        implementation_shortfall=.001,done=i%16==15,old_log_probability=float(log_probability[i])) for i in range(256)]
    artifact={k:v.detach().numpy().tolist() for k,v in model.state_dict().items()}
    good=train_execution_ppo(dict(provenance="OWN_PAPER_EXECUTION_POLICY",transitions=rows,initial_policy_state=artifact),epochs=1)
    assert good["status"]=="SHADOW_PPO_EXECUTION_CONTROLLER" and not good["operational"]
    rows[0]["old_log_probability"]+=1
    bad=train_execution_ppo(dict(provenance="OWN_PAPER_EXECUTION_POLICY",transitions=rows,initial_policy_state=artifact),epochs=1)
    assert bad["status"]=="ROLLOUT_NOT_FROM_SUPPLIED_POLICY"


def test_broker_boundary_does_not_submit_research_or_external_real_orders():
    at=now()
    proposal=ExecutionProposal("key","A",6,"BUY","model",False,at,100.)
    assert prepare_paper_order(proposal,clock=at,market_data_verified=True)["status"]=="RESEARCH_MODEL_NOT_AUTHORIZED"
    approved=ExecutionProposal("key","A",6,"BUY","model",True,at,100.)
    class Real:mode="REAL"
    assert prepare_paper_order(approved,clock=at,adapter=Real(),market_data_verified=True)["status"]=="EXTERNAL_REAL_TRADING_NOT_ENABLED"
    assert not prepare_paper_order(approved,clock=at,market_data_verified=True)["submitted"]


def test_graph_keeps_signed_relations_training_only_and_rejects_overlapping_splits():
    pytest.importorskip("torch")
    from finding_alphas.research.quant_neural import train_graph_candidate

    rng=np.random.default_rng(51)
    signal=rng.normal(0,.01,115)
    returns=np.c_[signal,-signal,np.zeros(115)]
    features=returns[:,:,None]
    target=.25*returns
    train,validation,test=np.r_[5:40],np.r_[45:75],np.r_[80:115]
    altered=returns.copy()
    altered[40:,1]=signal[40:]
    first=train_graph_candidate(features,returns,target,train,validation,test,epochs=1)
    second=train_graph_candidate(features,altered,target,train,validation,test,epochs=1)
    assert first==second
    adjacency=np.asarray(first["artifact"]["adjacency"])
    assert first["negative_edges"]==1 and adjacency[0,1]<0 and adjacency[2,2]==1.
    assert first["graph_last_observation_index"]==39
    bad=train_graph_candidate(features,returns,target,train,validation,np.r_[74:115],epochs=1)
    assert bad["status"]=="INVALID_GRAPH_SPLITS"


def test_four_layer_pipeline_registers_trials_and_keeps_the_book_untouched(services):
    from finding_alphas.research.alpha_pipeline import run_alpha_pipeline
    from finding_alphas.portfolio.evidence import freeze_selection
    client,service=services
    stamp=now();p=panel(440,6)
    days=[stamp.date()-timedelta(days=len(p)-i) for i in range(len(p))]
    for i in range(7):
        symbol=f"A{i}" if i<6 else "ACWI"
        prices=p[:,i] if i<6 else p.mean(axis=1)
        packet=dict(base_currency="EUR",prices={str(d):float(v) for d,v in zip(days,prices)})
        service.db.execute("INSERT INTO evaluation_capture VALUES(%s,%s,%s,%s)",(f"capture{i}",symbol,stamp,Jsonb(packet)))
        if i<6:
            s=sample(uuid4())|dict(symbol=symbol,cik=1000+i,status="COMPLETE",as_of=stamp.isoformat())
            s["risks"]["annualized_volatility"]=.2
            s["selection_evidence"]=freeze_selection(s,{},stamp)
            service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",(s["id"],symbol,stamp,Jsonb(s)))
    before=service.db.all("SELECT * FROM paper_event")
    result=run_alpha_pipeline(service.db,budget=32,graph=False)
    assert result["status"]=="RESEARCH_ONLY" and not result["operational"]
    assert set(result["layers"])=={"features","discovery","allocation","execution"}
    assert result["split"]["training_last_label"]<result["split"]["validation_first_feature"]<result["split"]["untouched_test_first_feature"]
    count=service.db.one("SELECT count(*) AS n FROM app_config WHERE key LIKE 'alpha_formula_trial:%%'")["n"]
    assert count>=result["layers"]["discovery"]["evaluated"]>0
    assert service.db.all("SELECT * FROM paper_event")==before
    assert client.get("/api/portfolio/alpha-pipeline").json()["report"]["dataset_id"]==result["dataset_id"]
    assert client.post("/api/portfolio/alpha-pipeline",json={"budget":1000000}).status_code==422
