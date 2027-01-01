"""Current-rule counterfactual accounting over a supplied historical universe."""
from collections import Counter
from datetime import date

from finding_alphas.portfolio.replay import replay_manager
from finding_alphas.portfolio.frictions import FeeSchedule
from .alphas import digest
from .counterfactual import reconstruct_snapshot
from .world_validation import compare_curves, trade_statistics


def capital_summary(replay):
    events=replay["events"]
    counts=Counter(event["kind"] for event in events)
    capital_events=[event for event in events if event.get("realized_pnl_cents") is not None]
    positions=replay["ending_positions"]
    unrealized=[position["unrealized_capital_gain_cents"] for position in positions]
    return dict(initial_capital_eur=replay["initial_cents"]/100,
        final_net_capital_eur=replay["final_net_nav_cents"]/100,
        total_net_gain_eur=(replay["final_net_nav_cents"]-replay["initial_cents"])/100,
        total_net_return=replay["total_return"],purchases=counts["BUY"],sales=counts["SELL"],
        delisting_settlements=counts["DELISTING_SETTLEMENT"],
        realized_capital_gain_eur=sum(event["realized_pnl_cents"] for event in capital_events)/100,
        unrealized_capital_gain_eur=sum(unrealized)/100
            if replay["final_marks_complete"] and all(value is not None for value in unrealized) else None,
        dividends_paid_eur=sum(event["amount_cents"] for event in events if event["kind"]=="DIVIDEND_PAYMENT")/100,
        final_tax_reserve_eur=replay["curve"][-1]["reserve_cents"]/100 if replay["curve"] else None,
        final_cash_eur=replay["curve"][-1]["cash_cents"]/100 if replay["curve"] else None,
        final_receivables_eur=replay["curve"][-1]["receivables_cents"]/100 if replay["curve"] else None,
        purchases_not_distinct_companies=True,closed_sale_statistics=trade_statistics(events),
        accounting_complete=replay["final_marks_complete"])


def compare_trade_discipline(snapshots,market,*,current=None,**options):
    baseline=replay_manager(snapshots,market,trade_discipline=False,**options)
    if current is None:
        current=replay_manager(snapshots,market,**options)

    def measures(report):
        curve=report["curve"]
        trades=[event for event in report["events"] if event["kind"] in {"BUY","SELL"}]
        reference={str(day):value for day,value in (options.get("benchmark") or {}).items()}
        opportunity=[]
        for before,after in zip(curve,curve[1:]):
            first,last=reference.get(before["date"]),reference.get(after["date"])
            if first and last and first>0 and last>0 and before["net_nav_cents"]>0:
                available=max(0,before["cash_cents"]-before["reserve_cents"])
                opportunity.append(available*(last/first-1)/100)
        return dict(status=report["status"],net_return=report["total_return"],
            maximum_drawdown=min((row["drawdown"] for row in curve),default=None),
            buys=sum(event["kind"]=="BUY" for event in trades),sales=sum(event["kind"]=="SELL" for event in trades),
            turnover_eur=sum(event.get("amount_cents",event.get("proceeds_cents",0)) for event in trades)/100,
            fees_eur=sum(event["fees_cents"] for event in trades)/100,
            final_cash_eur=(curve[-1]["cash_cents"]-curve[-1]["reserve_cents"])/100 if curve else None,
            cash_benchmark_opportunity_eur=sum(opportunity) if opportunity else None,
            cash_benchmark_intervals=len(opportunity),blocked=report["blocked"])

    return dict(baseline=measures(baseline),revised=measures(current),
                basis="Reproducción aislada con el mismo capital, fechas, datos y costes. "
                      "La oportunidad de caja estima el retorno de referencia sobre efectivo disponible.")


def run_manager_backtest(packet, *, filters, start=date(2010,1,1),end,initial_cents=2_500_000,model=None,
                         compare_discipline=False):
    """Use every supplied issuer and decision date, without selecting a ticker sample."""
    if start>=end:
        raise ValueError("La fecha inicial debe ser anterior a la final.")
    market=packet.get("market") or {}
    rows=packet.get("historical_inputs") or []
    protocol=dict(start=str(start),end=str(end),initial_capital_eur=initial_cents/100,
        fixed_filters=filters,input_sha256=digest(packet),rebalance_sessions=1,
        symbols_supplied=sorted(market),historical_input_count=len(rows),
        strategy="CURRENT_VALUATION_SELECTION_ALLOCATION_AND_FIFO_REPLAY",benchmark_required=False)
    if not rows or not market:
        return dict(status="HISTORICAL_INPUTS_REQUIRED",protocol=protocol,performance=None,
                    reconstruction_errors=[],operational=False)
    snapshots=[];errors=[]
    for index,row in enumerate(rows):
        if not str(start)<=row["as_of"][:10]<=str(end):
            continue
        try:
            snapshots.append(reconstruct_snapshot(row,market,filters,model=model,include_diagnostics=False))
        except (ValueError,KeyError,TypeError) as exc:
            errors.append(dict(row=index,symbol=(row.get("identity") or {}).get("symbol"),reason=str(exc)))
    if errors or not snapshots:
        return dict(status="HISTORICAL_INPUTS_INCOMPLETE",protocol=protocol,performance=None,
                    reconstruction_errors=errors,operational=False)
    tariff=FeeSchedule(**packet["broker_tariff"]) if packet.get("broker_tariff") else None
    options=dict(start=start,end=end,initial_cents=initial_cents,rebalance_every=1,max_sessions=6000,
                 broker_tariff=tariff,benchmark=packet.get("benchmark"),
                 universe_verified=bool((packet.get("universe_manifest") or {}).get("verified")))
    replay=replay_manager(snapshots,market,**options)
    reference=packet.get("benchmark") or {row["date"]:1. for row in replay["curve"]}
    comparison=compare_curves(replay["curve"],reference)
    coverage=dict(first_input=min(s["as_of"] for s in snapshots),last_input=max(s["as_of"] for s in snapshots),
        reconstructed=len(snapshots),symbols_reconstructed=len({s["symbol"] for s in snapshots}),
        symbols_without_inputs=sorted(set(market)-{s["symbol"] for s in snapshots}),
        universe_manifest=packet.get("universe_manifest"),data_limitations=packet.get("limitations",[]))
    result=dict(status="DESCRIPTIVE_CURRENT_RULES_BACKTEST",protocol=protocol,coverage=coverage,
        performance=capital_summary(replay),risk_metrics=comparison.get("strategy"),
        benchmark_comparison=comparison if packet.get("benchmark") else None,
        reconstruction_errors=[],replay=replay,operational=False,
        limitations=["Simulación diaria con ejecución posterior. La precisión depende de la cobertura de las entradas.",
            "Las capas macro, lingüísticas y neuronales requieren entradas y modelos disponibles en cada fecha."])
    if compare_discipline:
        result["discipline_comparison"]=compare_trade_discipline(snapshots,market,current=replay,**options)
    return result
