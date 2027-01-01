"""Reconstruct today's valuation/selection on dated inputs, outside the live archive.

The simulated information date is not a claim that a decision was really recorded
then. Existing dossiers, trades and calibrations are never rewritten or promoted.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import date,datetime,timezone
from uuid import UUID

from .alphas import digest
from .capital_cost import estimate_capital_cost
from .context import information_audit
from .long_value import long_value
from .memorandum import investment_memo
from .qualitative import qualitative_context
from .risk import daily_returns,market_signals,metrics
from .service import RESEARCH_VERSION
from .valuation import ModelInputs,analytics,value_equity
from .world_validation import validate_dataset
from finding_alphas.portfolio.evidence import freeze_selection
from finding_alphas.portfolio.liquidity import daily_liquidity

VERSION="current-rules-counterfactual-2"


def _dated(packet,stamp,label):
    value=packet.get("available_at") or packet.get("observed_at")
    if not value:raise ValueError(label+"_AVAILABILITY_MISSING")
    at=datetime.fromisoformat(value)
    if at.tzinfo is None or at>stamp:raise ValueError(label+"_FUTURE_OR_UNDATED")


def reconstruct_snapshot(row,market,filters, *, model=None,include_diagnostics=True):
    """Use financial observations supplied for that date, with current functions."""
    stamp=datetime.fromisoformat(row["as_of"])
    if stamp.tzinfo is None:raise ValueError("SIMULATED_TIMEZONE_MISSING")
    _dated(row["identity"],stamp,"IDENTITY")
    _dated(row["shares"],stamp,"SHARES")
    identity=row["identity"];symbol=identity["symbol"];currency=identity["reporting_currency"]
    if identity["quote_currency"]!=currency:raise ValueError("CROSS_CURRENCY_PRICE_NOT_RECONCILED")
    years=deepcopy(row.get("annual") or [])
    for year in years:
        if not year.get("published_on") or year["published_on"][:10]>stamp.date().isoformat():
            raise ValueError("FUTURE_OR_UNDATED_FINANCIALS")
        if year["period_end"]>stamp.date().isoformat():raise ValueError("FUTURE_FINANCIAL_PERIOD")
        for observation in (year.get("observations") or {}).values():
            if not observation.get("published_on") or observation["published_on"][:10]>str(stamp.date()):
                raise ValueError("FUTURE_OR_UNDATED_FINANCIAL_OBSERVATION")
    if not years:raise ValueError("DATED_FINANCIAL_INPUTS_MISSING")
    years.sort(key=lambda r:r["period_end"],reverse=True)
    packet=market.get(symbol) or {};day=str(stamp.date())
    price=(packet.get("execution_prices") or {}).get(day)
    fx=(packet.get("execution_fx") or {}).get(day)
    if currency=="EUR":fx=1.
    if not price or not fx or price<=0 or fx<=0:raise ValueError("DATED_PRICE_OR_FX_MISSING")
    price=float(price)/float(fx);shares=float(row["shares"]["value"])
    if shares<=0:raise ValueError("COMPARABLE_SHARES_MISSING")
    params=model or ModelInputs(discount_mode="AUTO")
    financial=identity["sector_key"] in {"BANKS","INSURANCE"}
    capital=shares*price;capital_details=None
    history=[]
    for d,p in sorted((packet.get("research_prices") or {}).items()):
        if d>day or not p or p<=0:continue
        at=datetime.fromisoformat(d+"T00:00:00+00:00")
        if (stamp.date()-at.date()).days>800:continue
        historical_fx=1. if currency=="EUR" else (packet.get("execution_fx") or {}).get(d)
        if not historical_fx or historical_fx<=0:raise ValueError("HISTORICAL_PRICE_FX_MISSING")
        history.append(dict(at=at,adjusted_close=float(p)/float(historical_fx)))
    profile={}
    if params.discount_mode=="AUTO":
        reference=row.get("riskfree") or {};_dated(reference,stamp,"RISKFREE")
        if reference.get("currency")!=currency:raise ValueError("RISKFREE_CURRENCY_MISMATCH")
        if packet.get("local_beta_benchmark_currency")!=currency:raise ValueError("BETA_BENCHMARK_CURRENCY_UNVERIFIED")
        asset={d:r for d,r in daily_returns(history).items()}
        bench={date.fromisoformat(d):p for d,p in (packet.get("local_beta_benchmark") or {}).items() if d<=day and p and p>0}
        benchmark_rows=[dict(at=datetime.combine(d,datetime.min.time(),tzinfo=timezone.utc),adjusted_close=p) for d,p in sorted(bench.items())]
        from .risk import compare_returns
        beta=compare_returns(asset,daily_returns(benchmark_rows)).get("beta")
        if beta is None:raise ValueError("HISTORICAL_BETA_INPUTS_MISSING")
        profile["beta"]=beta
        rate,capital_details=estimate_capital_cost(profile,years[0]["values"],capital,reference,
            financial=financial,as_of=stamp.date(),equity_risk_premium=params.equity_risk_premium,country_premium=params.country_risk_premium)
        capital_details["beta_basis"]="Histórico anterior a la fecha simulada; misma fórmula CAPM/WACC"
        params=replace(params,discount_rate=rate)
    valuation=value_equity(years,price,shares,params,financial=financial,capital_assumptions=capital_details,sector_key=identity["sector_key"])
    statistics=analytics(years,capital);statistics["market_cap_eur"]=capital*float(fx)
    volumes=packet.get("volume") or {};days=[r["at"].date().isoformat() for r in history][-20:]
    observed=[volumes.get(d) for d in days]
    raw_closes=[(packet.get("execution_prices") or {}).get(d) for d in days]
    average_volume,turnover=daily_liquidity(raw_closes,observed,eur_per_price_unit=1)
    statistics.update(average_daily_volume_20d=average_volume,daily_turnover_eur=turnover)
    if valuation.get("price") is not None and valuation["price"]>0:statistics["margin_of_safety"]=1-price/valuation["price"]
    if statistics.get("roic") is not None:statistics["roic_spread"]=statistics["roic"]-params.discount_rate
    keys=(["price_earnings","price_book","roe","revenue_growth","net_margin","debt_to_equity"] if financial else
        ["price_earnings","price_book","roe","revenue_growth","cfo_margin","operating_margin","fcf_margin","roic","roiic_5y","fcf_conversion"])
    causal_market=dict(history=history,execution_price=price,fx=fx,volumes=observed,
                       turnover_closes_eur=raw_closes,beta=profile.get("beta"))
    identifier=str(UUID(digest(dict(row=row,market=causal_market,model=vars(params),filters=filters,version=VERSION))[:32]))
    snapshot=dict(id=identifier,symbol=symbol,name=identity.get("name",symbol),version=RESEARCH_VERSION,as_of=stamp.isoformat(),
        reporting_currency=currency,country=identity["country"],sector=identity["sector_key"],financial=financial,cik=identity.get("cik"),isin=identity.get("isin"),
        security_identity=deepcopy(identity["security_identity"]),research_scope=deepcopy(identity["research_scope"]),
        quote=dict(price=str(price),currency=currency,observed_at=stamp.isoformat()),
        fx=dict(eur_per_unit=str(fx),date=day),annual=years,metrics=statistics,valuation=valuation,status=valuation["status"],
        liquidity_basis="MEAN_DAILY_EUR_CLOSE_TIMES_VOLUME",
        risks=metrics(daily_returns(history).values()),signals=market_signals(history),company={},filings=[],warnings=[],
        controls=dict(balance=years[0].get("balance","MISSING"),
            conflicting_fields=sorted({metric for r in years[0].get("disagreements",[]) if r["accession"] is None for metric in r["metrics"]}),
            coverage=sum(statistics.get(k) is not None for k in keys)/len(keys),coverage_indicators=keys,
            fiscal_age_days=(stamp.date()-date.fromisoformat(years[0]["period_end"])).days,share_basis="ACCIONES ACTUALES",publication_dated=True,
            working_capital_observed=valuation.get("assumptions",{}).get("working_capital_basis")=="OBSERVED",sector_identified=True))
    for field in ("macro_context","primary_evidence"):
        if row.get(field):
            _dated(row[field],stamp,field.upper());snapshot[field]=deepcopy(row[field])
            for document in row[field].get("documents",[]):
                _dated(dict(available_at=document.get("retrieved_at")),stamp,"PRIMARY_DOCUMENT")
    snapshot["information_audit"]=information_audit(snapshot)
    snapshot["qualitative_context"]=qualitative_context(snapshot,as_of=stamp)
    if include_diagnostics:
        snapshot["long_horizon_value"]=long_value(snapshot,macro=snapshot.get("macro_context"))
        snapshot["investment_memo"]=investment_memo(snapshot,filters)
    snapshot["selection_evidence"]=freeze_selection(snapshot,filters,stamp)
    snapshot["counterfactual_provenance"]=dict(version=VERSION,source_input_sha256=digest(row),causal_market_sha256=digest(causal_market),
        simulated_as_of=stamp.isoformat(),record_type="RETROSPECTIVE_RECONSTRUCTION_NOT_ORIGINAL_LIVE_DECISION")
    return snapshot


def validate_counterfactual(packet, *, end,filters,model=None):
    """Rebuild inputs with fixed current rules and submit to the full replay audit."""
    snapshots=[];rejected=[]
    for i,row in enumerate(packet.get("historical_inputs") or []):
        try:snapshots.append(reconstruct_snapshot(row,packet.get("market") or {},filters,model=model))
        except (ValueError,KeyError,TypeError) as exc:rejected.append(dict(row=i,reason=str(exc) if isinstance(exc,ValueError) else "REQUIRED_INPUT_MISSING"))
    result=validate_dataset(dict(packet,snapshots=snapshots,counterfactual_reconstruction_errors=rejected),end=end)
    result["tested_rules_outperformed"]=result["manager_wins"]
    result["manager_wins"]=None
    result["full_manager_validated"]=False
    if result["comparison"] is not None:result["status"]="COUNTERFACTUAL_RULES_EVALUATED"
    result["protocol"]["holdout_interpretation"]="RETROSPECTIVE_FINAL_FIVE_YEARS_NOT_AN_INDEPENDENT_UNSEEN_TEST"
    result["protocol"]["gates"]=[g for g in result["protocol"]["gates"] if "withheld" not in g]
    result["counterfactual"]=dict(version=VERSION,mode="CURRENT_RULES_ON_HISTORICAL_INFORMATION",fixed_filters=deepcopy(filters),
        reconstructed=len(snapshots),rejected=rejected,original_live_archive_required=False,
        replayed_components=["DCF y coste de capital","horquillas y vetos actuales","argumentos financieros reproducibles","asignación, operaciones y costes del replay"],
        limitations=["Requiere entradas históricas fechadas: no requiere que el gestor existiera entonces.",
            "No reconstruye una opinión lingüística libre ni noticias no archivadas. El contexto cualitativo reproducible se limita a la evidencia suministrada.",
            "Las calibraciones aprendidas en producción y el agente intradía no se trasplantan al pasado; este replay no valida esas capas.",
            "Diseñar las reglas en 2026 y probarlas sobre el pasado es una prueba retrospectiva, no una validación independiente futura."])
    return result
