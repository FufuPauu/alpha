"""Comparable 63-session price returns. No cross-issuer state or future labels."""
from statistics import median, mean, stdev
from math import sqrt, prod, isfinite
import numpy as np
from .financial_hub_pipeline import run_independent_models, agent_ensemble

H = 63
COST = .005


def blocks(view):
    x = view["model_values"]
    return [prod(1+r for r in x[i-H:i])-1 for i in range(len(x),H-1,-H)][::-1]


def quantitative(view):
    x = blocks(view)
    return dict(estimate=mean(x), returns=x, formula="media de bloques sin solapamiento")


def legacy_heuristic(view):
    x = blocks(view)[-4:]
    return dict(estimate=median(x), recent=x, formula="mediana de los cuatro últimos bloques")


def heuristic(view):
    """Shrink the latest median using only errors on previously completed blocks."""
    x = blocks(view)
    past = [(median(x[i-4:i]),x[i]) for i in range(4,len(x))]
    cross = sum(a*b for a,b in past)
    energy = sum(a*a for a,_ in past)
    scale = min(1.,max(0.,cross/(energy+.04)))
    return dict(estimate=scale*median(x[-4:]),recent=x[-4:],scale=scale,examples=len(past),
                formula="mediana reciente por coeficiente regularizado entre cero y uno")


def stochastic(view):
    x = np.array(blocks(view))
    draws = np.random.default_rng(42).choice(x,(4096,len(x))).mean(axis=1)
    return dict(estimate=float(draws.mean()), p05=float(np.quantile(draws,.05)), seed=42, draws=len(draws),
                formula="bootstrap de medias de bloques con reposición")


def probabilistic(view):
    x = blocks(view)
    positive = [v for v in x if v>0]
    negative = [v for v in x if v<=0]
    p = (len(positive)+1)/(len(x)+2)
    gain, loss = mean(positive or [0]), mean(negative or [0])
    return dict(estimate=p*gain+(1-p)*loss, p=p, gain=gain, loss=loss, wins=len(positive), n=len(x),
                formula="p=(aciertos+1)/(n+2), EV=p*ganancia+(1-p)*pérdida")


def neural(view):
    # Replay every matured example in date order. The current label never enters its own fit.
    x = np.asarray(view["model_values"])
    w = np.random.default_rng(7).normal(size=(4,6))
    v = np.zeros(6)
    start = H
    count, loss, baseline = 0, 0., 0.
    prior = view.get("checkpoint")
    if prior:
        start = view["dates"].index(prior["trained_through"])+1
        weights = prior["weights"]
        if (start < H or len(weights) != 6
                or any(type(w) not in (int, float) or not isfinite(w) for w in weights)
                or type(prior["examples"]) is not int or prior["examples"] < 1
                or any(type(prior[k]) not in (int, float) or not 0 <= prior[k] < float("inf")
                       for k in ("loss_sum", "baseline_sum"))):
            raise ValueError("Estado neuronal incompatible")
        v = np.array(prior["weights"],dtype=float)
        count, loss, baseline = prior["examples"], prior["loss_sum"], prior["baseline_sum"]
    through = view["dates"][start-1]
    updates = []
    def hidden(i):
        return np.tanh(np.array([1, *[x[i-n:i].sum() for n in (5,21,H)]]) @ w)
    for i in range(start,len(x)-H+1,H):
        h = hidden(i)
        target = float(np.prod(1+x[i:i+H])-1)
        error = float(h@v)-target
        loss += error**2
        baseline += target**2
        count += 1
        through = view["dates"][i+H-1]
        updates.append(dict(through=through,activation=h.tolist(),prediction=float(h@v),target=target,error=error))
        v -= .05*error*h
    return dict(estimate=float(hidden(len(x))@v), weights=v.tolist(), seed=7, examples=count,
                trained_through=through, loss_sum=loss, baseline_sum=baseline,updates=updates,
                mse=loss/count, baseline=baseline/count, mode="SHADOW",
                formula="tanh(entradas W) v, paso SGD 0.05, error previo a cada actualización")


MODELS = dict(quantitative=quantitative,heuristic=heuristic,stochastic=stochastic,
              probabilistic=probabilistic,neural=neural)


def consensus(votes):
    """The bootstrap samples the same mean. Use its tail only for stress."""
    return median(v for name,v in votes.items() if name!="stochastic")


def price_models(view, checkpoint=None, *, legacy=False):
    inputs = {k:view[k] for k in ("version","model_values","dates")}
    models = MODELS.copy()
    if legacy:
        models["heuristic"] = legacy_heuristic
    if checkpoint:
        models["neural"] = lambda data: neural(data | {"checkpoint":checkpoint})
    batch = run_independent_models(inputs, models)
    agents = agent_ensemble(batch)
    if agents["failed_models"]:
        raise ValueError(str(agents["failed_models"]))
    results = agents["individual_results"]
    included = sorted(set(results)-{"neural"})
    votes = [results[name]["estimate"] for name in included]
    if not legacy:
        votes = [results[name]["estimate"] for name in included if name!="stochastic"]
    gross = median(votes)
    noise = median(abs(v-gross) for v in votes)
    # Never discard raw shocks in the risk penalty.
    original = blocks(dict(model_values=[p["value"] for p in view["raw_points"]]))
    penalty = 2*stdev(original)/sqrt(len(original))
    lower = min(gross-noise-penalty,results["stochastic"]["p05"],mean(original)-penalty)-COST
    synthesis = dict(status="COMPLETED",included_models=included,horizon_sessions=H,
                     gross=gross,disagreement=noise,raw_returns=original,penalty=penalty,cost=COST,
                     net_ev=gross-COST,conservative_ev=lower,
                     formula="mín(mediana - MAD - 2s/raíz(n), P05 bootstrap, media bruta - 2s/raíz(n)) - coste")
    if not legacy:
        synthesis.update(aggregation="median-v2",voters=[k for k in included if k!="stochastic"])
    return batch["outputs"], synthesis


def committee(view, valuation, years, checkpoint=None, *, legacy=False):
    outputs, synthesis = price_models(view, checkpoint,legacy=legacy)
    gross, original = synthesis["gross"], synthesis["raw_returns"]
    a = valuation["assumptions"]
    scenarios = [v["price"] for v in valuation.get("scenarios",{}).values()] or [valuation["price"]]
    upside = valuation["upside"]
    def review(ok,*evidence):
        return dict(status="PASS" if ok else "FAIL",evidence=list(evidence))
    return dict(independent_models=outputs,agent_synthesis=synthesis,
                thesis_review=review(min(scenarios)<=valuation["price"]<=max(scenarios),
                    f"Potencial fundamental {upside:.2%}. EV de precio a 63 sesiones {gross-COST:.2%}.",
                    "Discrepancia entre horizontes" if upside*(gross-COST)<0 else "Signos compatibles",
                    f"Valor mínimo entre escenarios {min(scenarios):.4f}"),
                subjectivity_review=review(a["discount_rate"]>a["terminal_growth"] or valuation["method"]=="RESIDUAL_INCOME",
                    f"Descuento supuesto {a['discount_rate']:.2%}, crecimiento {a['terminal_growth']:.2%}.",
                    "Coste supuesto del 0,5%. Votos correlacionados. La red se evalúa sin voto."),
                failure_review=review(all(y["balance"]=="PASS" for y in years[:2]) and len(original)>=12,
                    f"Peor bloque sin suavizar {min(original):.2%}. Extremos filtrados {view['outlier_count']}.",
                    "El margen de estrés no garantiza cobertura. Riesgo de régimen, divisa y costes.",
                    "Sin replay fiscal si faltan fechas de publicación."))


def review_metrics(snapshot):
    """Empirical tail of net 63-session returns. Retain fractional mass at the cut."""
    audit = snapshot["pre_delivery_audit"]
    synthesis = audit["agent_synthesis"]
    net = sorted(r - COST for r in synthesis["raw_returns"])
    if len(net) < 12 or not all(map(isfinite, net)):
        raise ValueError("Invalid raw return sample")
    whole, remainder = divmod(len(net), 10)
    tail = (10 * sum(net[:whole]) + remainder * net[whole]) / len(net)
    return dict(block_count=len(net), net_loss_frequency=sum(r < 0 for r in net) / len(net),
                worst_decile_mean_net_return=tail, worst_net_return=net[0],
                neural_weight=0.0, combined_net_ev=synthesis["net_ev"],
                shadow_neural_net_ev=audit["independent_models"]["neural"]["result"]["estimate"] - COST)


def positive_ev(snapshot):
    s = snapshot.get("pre_delivery_audit",{}).get("agent_synthesis",{})
    upside = (snapshot.get("valuation") or {}).get("upside")
    return bool(snapshot.get("hub_parameters") and s.get("status")=="COMPLETED"
                and s.get("horizon_sessions")==H and s.get("cost")==COST
                and all(type(s.get(k)) in (int,float) and 0<s[k]<float("inf")
                        for k in ("net_ev","conservative_ev"))
                and s["conservative_ev"] <= s["net_ev"]
                and type(upside) in (float, int) and 0 < upside < float("inf"))


def historical_errors(view, folds):
    """Compare like-for-like 63-session forecasts at the same historical origins."""
    errors = {name: [] for name in ("quantitative","heuristic","stochastic","probabilistic","committee","zero")}
    for fold in folds:
        end = view["dates"].index(fold["origin"])+1
        past = dict(model_values=view["model_values"][:end])
        forecasts = {name: MODELS[name](past)["estimate"] for name in errors if name in MODELS}
        forecasts["committee"] = consensus(forecasts)
        forecasts["zero"] = 0.
        for name,value in forecasts.items():
            errors[name].append((value-fold["realized"])**2)
    return {name:sqrt(mean(values)) for name,values in errors.items()}
