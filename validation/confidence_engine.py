"""Dynamic layer weights with explicit node-to-layer penalties and overrides."""
import numpy as np
from validation.cross_layer_nodes import NODE_LAYERS

RATINGS = ("STRONG SELL", "SELL", "HOLD", "BUY", "STRONG BUY")


def rating(upside):
    return "STRONG BUY" if upside > .2 else "BUY" if upside >= .1 else "STRONG SELL" if upside < -.2 else "SELL" if upside <= -.1 else "HOLD"


def aggregate(ctx, nodes, bots):
    weights, targets, reasons = {}, {}, []
    for layer, base_weight in ctx.config.layer_weights.items():
        if layer in (4, 6) and not ctx.config.include_derived_valuations:
            continue
        result = ctx.results.get(layer)
        if not result or result.status != "OK" or result.target_price is None or result.confidence <= 0:
            continue
        weight = base_weight*result.confidence
        if result.confidence < .4:
            weight *= .5
        for node in nodes:
            if layer in NODE_LAYERS[node.node]:
                if node.status == "FAIL":
                    weight *= .5
                elif node.status == "WARNING":
                    weight *= .85
        if weight > 0:
            weights[str(layer)] = weight
            targets[str(layer)] = max(0., result.target_price)
    if ctx.config.blend_subjective_prices and bots.get("score") is not None and bots.get("effective_coverage", 0) > 0:
        cap = sum(weights.values())*ctx.config.subjective_weight/max(1-ctx.config.subjective_weight, 1e-9)
        weights["subjective"] = min(cap, ctx.config.subjective_weight*bots["effective_coverage"])
        targets["subjective"] = ctx.assumptions.market_price*(1+bots["score"]*ctx.config.subjective_upside_scale)
    weights = {k: v for k, v in weights.items() if v > 0}
    total = sum(weights.values())
    if total <= 0:
        return dict(status="INSUFFICIENT_DATA", target_price=None, upside=None, rating="UNRATED", weights={},
                    reasons=["No hay capas de valoración con datos válidos"], confidence=0.)
    normalized = {k: v/total for k, v in weights.items()}
    target = sum(normalized[k]*targets[k] for k in weights)
    upside = target/ctx.assumptions.market_price-1
    final_rating = rating(upside)
    if any(n.node == "V-10" and n.status == "FAIL" for n in nodes):
        final_rating = RATINGS[min(RATINGS.index(final_rating), 2)]
        reasons.append("Credit watch limita el rating máximo a HOLD")
    macro = ctx.results.get(6)
    if macro and macro.status == "OK" and (macro.metrics.get("recession_probability") or 0) > .8:
        final_rating = RATINGS[max(RATINGS.index(final_rating)-1, 0)]
        reasons.append("Probabilidad de recesión >80%: se reduce un nivel el rating")
    # Weighted model dispersion: not a statistical confidence interval.
    support, mass = [], []
    for key, weight in normalized.items():
        if key == "4" and "percentiles" in ctx.results[4].metrics:
            qs = ctx.results[4].metrics["percentiles"]
            values = [qs["p10"], qs["p50"], qs["p90"]]
            probs = [.2, .6, .2]
        elif key == "2" and "scenarios" in ctx.results[2].metrics:
            values = [v["target_price"] for v in ctx.results[2].metrics["scenarios"].values()]
            probs = [ctx.config.scenario_probabilities[k] for k in ctx.results[2].metrics["scenarios"]]
        else:
            values, probs = [targets[key]], [1.]
        support.extend(max(0., float(v)) for v in values)
        mass.extend(weight*p for p in probs)
    order = np.argsort(support)
    ordered, cumulative = np.asarray(support)[order], np.cumsum(np.asarray(mass)[order])
    quantiles = [float(ordered[min(np.searchsorted(cumulative, p), len(ordered)-1)]) for p in (.1, .9)]
    node_coverage = sum(n.status != "SKIPPED" for n in nodes)/len(nodes)
    eligible = {k:v for k,v in ctx.config.layer_weights.items() if k not in (0,8) and (ctx.config.include_derived_valuations or k not in (4,6))}
    coverage = sum(eligible.get(int(k), 0) for k in weights if k != "subjective")/max(sum(eligible.values()),1e-12)
    confidence = min(1., total/(sum(ctx.config.layer_weights.values())+ctx.config.subjective_weight))*node_coverage
    return dict(status="OK", target_price=target, upside=upside, rating=final_rating,
                raw_rating=rating(upside), weights=normalized, effective_weights=weights, targets=targets,
                model_dispersion_p10_p90=quantiles, interval_label="Dispersión de modelos; no IC predictivo calibrado",
                confidence=confidence, valuation_coverage=coverage, node_coverage=node_coverage,
                subjective_score=bots.get("score"), actionable=confidence >= .35 and coverage >= .5,
                decision_status="REVIEW_REQUIRED" if confidence < .35 or node_coverage < .5 else "MODEL_ESTIMATE",
                reasons=reasons+["MC y macro son escenarios del DCF; se excluyen del promedio por defecto para evitar contar la misma tesis varias veces.",
                                 "Los scores subjetivos no se convierten en precios sin calibración; se muestran como opinión separada."])
