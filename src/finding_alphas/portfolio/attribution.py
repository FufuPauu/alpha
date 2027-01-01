"""Decision feedback with explicit descriptive counterfactuals, never causal claims."""
from bisect import bisect_right
from collections import Counter
from datetime import datetime

import numpy as np


def decision_feedback(decisions,prices,benchmark, *, as_of,horizon=21):
    rows,skipped=[],Counter()
    for decision in decisions:
        doc=decision["document"]
        at=decision["at"] if isinstance(decision["at"],datetime) else datetime.fromisoformat(decision["at"])
        if at>as_of:
            skipped["FUTURE_DECISION"]+=1;continue
        history=prices.get(decision["symbol"],{})
        days=sorted(d for d,p in history.items() if d<=as_of.date() and p>0 and np.isfinite(p))
        first=bisect_right(days,at.date());last=first+horizon
        if last>=len(days):
            skipped["OUTCOME_NOT_MATURE"]+=1;continue
        if (days[first]-at.date()).days>7 or (days[last]-days[first]).days>2*horizon+14:
            skipped["OUTCOME_GAPS"]+=1;continue
        if benchmark.get(days[first],0)<=0 or benchmark.get(days[last],0)<=0:
            skipped["BENCHMARK_UNAVAILABLE"]+=1;continue
        asset=history[days[last]]/history[days[first]]-1
        reference=benchmark[days[last]]/benchmark[days[first]]-1
        old=float(doc.get("current_weight") or 0)
        target=float(doc.get("target_weight") if doc.get("target_weight") is not None else old)
        movement=doc.get("execution") or {}
        # A deferred order cannot be attributed the target's hypothetical market P&L.
        actual_weight=target if decision.get("status")=="EXECUTED" else old
        action_delta=actual_weight-old
        capital=float(doc.get("capital_cents") or 0)
        fee=int(movement.get("fees_cents") or 0)
        executed=bool(movement)
        costs=fee/capital if capital>0 else None
        gross=action_delta*asset
        forecast=(doc.get("forecast") or {}).get("horizons",{}).get(str(horizon))
        errors=[]
        if doc.get("settlement_reason") in {"QUOTE_EXPIRED","ANALYSIS_CHANGED_OR_UNAVAILABLE","PRICE_REQUIRES_RESEARCH_REFRESH"}:
            errors.append("EXECUTION_DATA_OR_TIMING")
        prediction_error=(asset-reference)-forecast["mean_active_return"] if forecast else None
        rows.append(dict(run_id=str(decision.get("run_id",decision.get("id",""))),symbol=decision["symbol"],
            decision_at=at.isoformat(),entry=str(days[first]),exit=str(days[last]),status=decision.get("status"),
            asset_return=asset,benchmark_return=reference,
            market_component=action_delta*reference,selection_component=action_delta*(asset-reference),
            incremental_gross_nav_effect=gross,fee_nav_drag=costs,
            incremental_net_nav_proxy=gross-costs if costs is not None else None,
            hold_counterfactual_nav_return=old*asset,cash_counterfactual_nav_return=0.,
            standard_size_counterfactual_nav_return=.05*asset,
            sizing_difference_vs_five_percent=(actual_weight-.05)*asset,
            forecast_error=prediction_error,forecast_monitor_key=forecast.get("monitor_key") if forecast else None,
            forecast_reference_width=(forecast["p95_active"]-forecast["p05_active"]) if forecast and
                forecast.get("p95_active") is not None and forecast.get("p05_active") is not None else None,
            process_errors=errors,executed=executed,
            signal_direction_matched=bool(action_delta*(asset-reference)>0) if action_delta else None))
    independent={}
    for row in sorted(rows,key=lambda r:(r["decision_at"],r["symbol"])):
        key=row["symbol"]
        if key not in independent or row["entry"]>independent[key][-1]["exit"]:
            independent.setdefault(key,[]).append(row)
    sample=[r for group in independent.values() for r in group]
    errors=[r["forecast_error"] for r in sample if r["forecast_error"] is not None]
    monitoring={}
    for key in {r["forecast_monitor_key"] for r in sample if r["forecast_monitor_key"]}:
        observed=[r for r in sample if r["forecast_monitor_key"]==key and r["forecast_reference_width"] is not None
                  and r["forecast_reference_width"]>1e-8]
        months=len({r["entry"][:7] for r in observed})
        if len(observed)<30 or len({r["symbol"] for r in observed})<10 or months<6:
            monitoring[key]=dict(status="INSUFFICIENT_MATURE_DECISION_FEEDBACK",observations=len(observed),months=months)
            continue
        error=np.array([r["forecast_error"] for r in observed])
        reference=np.array([r["forecast_reference_width"]/3.2897072539 for r in observed])
        scale=float(np.clip(np.sqrt(np.mean(error**2))/max(1e-6,float(np.sqrt(np.mean(reference**2)))),1,3))
        monitoring[key]=dict(status="MONITORED",observations=len(observed),months=months,
            uncertainty_multiplier=scale,optimism_correction=float(np.clip(error.mean(),-.03,0)),
            interpretation="Feedback maduro reduce exceso de confianza y optimismo; nunca amplía riesgo por una racha ganadora")
    return dict(version="decision-feedback-1",status="DESCRIPTIVE_FEEDBACK" if sample else "INSUFFICIENT_MATURE_DECISIONS",
        horizon_sessions=horizon,observations=len(sample),decisions_examined=len(decisions),skipped=dict(skipped),
        positive_incremental_outcomes=sum(r["incremental_gross_nav_effect"]>0 for r in sample),
        negative_incremental_outcomes=sum(r["incremental_gross_nav_effect"]<0 for r in sample),
        forecast_rmse=float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
        process_errors=dict(Counter(e for r in sample for e in r["process_errors"])),outcomes=sample,monitoring=monitoring,
        interpretation="Contrafactuales descriptivos a exposición constante; no resultado realizado FIFO ni efecto causal de la decisión",
        limitations=["El coste de oportunidad usa cierres posteriores a la decisión, no un precio intradía ejecutable.",
            "La reserva fiscal y operaciones intermedias no están atribuidas en esta aproximación; el replay contable las trata aparte.",
            "Un resultado favorable no certifica buena decisión y una pérdida aislada no certifica un error."])
