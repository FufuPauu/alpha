"""Falsifiable 15-calendar-year manager comparison; never backdates today's research."""
from datetime import date,datetime,timedelta
from collections import Counter
from pathlib import Path
from hashlib import sha256
import numpy as np
from finding_alphas.db import Jsonb,now
from .alphas import digest

VERSION="msci-world-validation-1"
KEY="world_validation:current"
WORLD_PROXY="IWDA.AS"


def validation_window(end):
    try:start=end.replace(year=end.year-15)
    except ValueError:start=end.replace(year=end.year-15,day=28)
    return start,end


def trade_statistics(events):
    sales=[event for event in events if event.get("kind")=="SELL"]
    net=np.array([event["realized_pnl_cents"]-event.get("incremental_reserve_cents",0)
                  for event in sales],dtype=float)
    positive=net[net>0];negative=net[net<0]
    return dict(sales=len(net),winning_sales=len(positive),losing_sales=len(negative),
        hit_rate=float(np.mean(net>0)) if len(net) else None,
        mean_net_realized_eur=float(net.mean()/100) if len(net) else None,
        profit_factor=float(positive.sum()/-negative.sum()) if len(negative) else None,
        net_realized_eur=float(net.sum()/100),fees_eur=sum(e.get("fees_cents",0) for e in events)/100,
        basis="REALIZED_SALE_EVENTS_AFTER_RECORDED_COST_BASIS_AND_INCREMENTAL_TAX_RESERVE",
        interpretation="Las ventas parciales cuentan como eventos. Las posiciones abiertas se reflejan en NAV y pueden cambiar el resultado final.")


def historical_audit(packet, *, start,end):
    snapshots=packet.get("snapshots",[]);market=packet.get("market",{})
    benchmark=packet.get("benchmark",{});meta=packet.get("benchmark_metadata") or {}
    universe=packet.get("universe_manifest") or {};issues=[]
    if packet.get("counterfactual_reconstruction_errors"):issues.append("COUNTERFACTUAL_INPUT_RECONSTRUCTION_FAILED")
    bdays=sorted(date.fromisoformat(d) for d,v in benchmark.items() if np.isfinite(v) and v>0 and str(start)<=d<=str(end))
    if not bdays or bdays[0]>start+timedelta(days=7) or bdays[-1]<end-timedelta(days=7) or len(bdays)<15*225:
        issues.append("BENCHMARK_15_YEAR_COVERAGE_MISSING")
    if meta.get("currency")!="EUR":issues.append("BENCHMARK_EUR_NOT_VERIFIED")
    if meta.get("index")!="MSCI_WORLD_NET_RETURN" or meta.get("kind")!="OFFICIAL_INDEX":
        issues.append("OFFICIAL_MSCI_WORLD_SERIES_MISSING_PROXY_ONLY")
    if not meta.get("source") or not meta.get("sha256"):issues.append("BENCHMARK_SOURCE_MANIFEST_MISSING")
    if not snapshots:issues.append("DATED_FUNDAMENTAL_SNAPSHOTS_MISSING")
    availability=[];bad_information=0
    for s in snapshots:
        available=(s.get("selection_evidence") or {}).get("available_at")
        if not available:bad_information+=1;continue
        try:
            stamp=datetime.fromisoformat(available);observed=datetime.fromisoformat(s["as_of"])
            if stamp.tzinfo is None or observed.tzinfo is None or observed>stamp:bad_information+=1;continue
        except (ValueError,KeyError,TypeError):bad_information+=1;continue
        availability.append(stamp.date())
        for annual in s.get("annual",[]):
            filed=annual.get("published_on")
            if not filed or filed[:10]>available[:10] or annual.get("period_end","")>available[:10]:bad_information+=1
    if not availability or min(availability)>start+timedelta(days=365):
        issues.append("NO_FUNDAMENTAL_DECISIONS_AT_BEGINNING_OF_WINDOW")
    if bad_information:issues.append("FILING_AVAILABILITY_PROVENANCE_INCOMPLETE")
    if (not universe.get("source") or not universe.get("sha256") or not universe.get("membership_intervals") or
        not universe.get("delistings_included") or universe.get("coverage_start","9999")>str(start) or
        universe.get("coverage_end","")<str(end)):
        issues.append("HISTORICAL_UNIVERSE_AND_DELISTINGS_MISSING")
    bad_prices=[s for s,p in market.items() if p.get("execution_basis")!="AS_TRADED" or not p.get("corporate_actions_complete")]
    if not market or bad_prices:issues.append("AS_TRADED_AND_CORPORATE_ACTION_INPUTS_UNVERIFIED")
    macro=packet.get("macro_manifest") or {}
    if not macro.get("vintages") or not macro.get("source"):
        issues.append("HISTORICAL_MACRO_RELEASE_VINTAGES_MISSING")
    return dict(status="INPUTS_DOCUMENTED" if not issues else "INSUFFICIENT_HISTORICAL_EVIDENCE",blockers=issues,
        requested_start=str(start),requested_end=str(end),requested_years=15,benchmark_sessions=len(bdays),
        snapshot_count=len(snapshots),first_frozen_decision=str(min(availability)) if availability else None,
        bad_information_records=bad_information,unverified_price_symbols=len(bad_prices),
        benchmark_kind=meta.get("kind"),benchmark_symbol=meta.get("symbol"),
        interpretation="Auditoría de documentos y fechas; las marcas de un JSON no constituyen certificación independiente del proveedor")


def compare_curves(curve,benchmark, *, bootstrap=1000,seed=81,risk_free_annual=0.):
    if not 200<=bootstrap<=4000:raise ValueError("Bootstrap budget outside domain")
    if not np.isfinite(risk_free_annual) or risk_free_annual <= -1:
        raise ValueError("Risk-free return outside domain")
    ordered=sorted(curve,key=lambda row:row["date"])
    if len({row["date"] for row in ordered}) != len(ordered):
        raise ValueError("Duplicate NAV dates")
    rows=[]
    for row in ordered:
        value=row["net_nav_cents"]
        if not np.isfinite(value) or value<=0:
            raise ValueError("Nonpositive or nonfinite NAV")
        reference=benchmark.get(row["date"])
        if reference is not None and np.isfinite(reference) and reference>0:
            rows.append(row)
    if len(rows)<253:return dict(status="INSUFFICIENT_COMMON_DATES",observations=len(rows))
    strategy=np.array([r["net_nav_cents"] for r in rows],dtype=float)
    reference=np.array([benchmark[r["date"]] for r in rows],dtype=float)
    active=np.diff(np.log(strategy))-np.diff(np.log(reference))
    years=(date.fromisoformat(rows[-1]["date"])-date.fromisoformat(rows[0]["date"])).days/365.25
    if years<=0:return dict(status="INVALID_TIME_WINDOW")
    annualization=(len(rows)-1)/years
    gaps=np.array([(date.fromisoformat(b["date"])-date.fromisoformat(a["date"])).days
                   for a,b in zip(rows,rows[1:])])
    rf=np.expm1(np.log1p(risk_free_annual)*gaps/365.25)
    def statistics(values):
        peak=np.maximum.accumulate(values);r=values[1:]/values[:-1]-1
        q=np.quantile(r,.05)
        excess=r-rf
        deviation=float(np.std(excess,ddof=1))
        downside=float(np.sqrt(np.mean(np.minimum(excess,0)**2)))
        mean=float(excess.mean())
        return dict(total_return=float(values[-1]/values[0]-1),cagr=float((values[-1]/values[0])**(1/years)-1),
            max_drawdown=float(np.min(values/peak-1)),es95_daily=float(-r[r<=q].mean()),
            annualized_volatility=float(np.std(r,ddof=1)*np.sqrt(annualization)),
            sharpe=mean/deviation*np.sqrt(annualization) if deviation>1e-12 else None,
            sortino=mean/downside*np.sqrt(annualization) if downside>1e-12 else None,
            positive_interval_fraction=float(np.mean(r>0)),risk_free_annual=risk_free_annual)
    rng=np.random.default_rng(seed);means=[];block=21;n=len(active)
    for _ in range(bootstrap):
        starts=rng.integers(0,n,size=int(np.ceil(n/block)))
        idx=((starts[:,None]+np.arange(block))%n).ravel()[:n]
        means.append(float(active[idx].mean()*annualization))
    interval=np.quantile(means,[.025,.975])
    by_year={}
    for year in sorted({r["date"][:4] for r in rows}):
        selected=[i for i,r in enumerate(rows) if r["date"].startswith(year)]
        if len(selected)>1:
            i,j=max(0,selected[0]-1),selected[-1]
            by_year[year]=dict(strategy=float(strategy[j]/strategy[i]-1),benchmark=float(reference[j]/reference[i]-1))
    windows={}
    for span in (252,756,1260):
        if len(rows)>span:
            excess=(strategy[span:]/strategy[:-span])/(reference[span:]/reference[:-span])-1
            windows[str(span)]=dict(windows=len(excess),win_fraction=float(np.mean(excess>0)),worst_relative=float(excess.min()))
    return dict(status="DESCRIPTIVE_COMPARISON",observations=len(rows),calendar_years=years,
        strategy=statistics(strategy),benchmark=statistics(reference),annual_returns=by_year,rolling_windows=windows,
        annual_log_active_interval95=interval.tolist(),positive_lower_bound=bool(interval[0]>0),
        tracking_error=float(np.std(active,ddof=1)*np.sqrt(annualization)),
        information_ratio=float(active.mean()/np.std(active,ddof=1)*np.sqrt(annualization))
            if np.std(active,ddof=1)>1e-12 else None,
        annualization=annualization,maximum_calendar_gap_days=int(gaps.max()),
        interval_basis="COMMON_OBSERVATION_INTERVALS",risk_free_basis="CONSTANT_ANNUAL_ASSUMPTION",
        interpretation="Bootstrap circular de bloques de 21 sesiones; intervalo descriptivo, sin corregir todos los ensayos ni probar causalidad")


def validate_dataset(packet, *, end,register=None):
    root=Path(__file__).resolve().parents[1]
    source_files=[*sorted((root/"portfolio").glob("*.py")),*sorted((root/"research").glob("*.py"))]
    code=digest({str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest() for p in source_files})
    start,end=validation_window(end);identity=digest(dict(version=VERSION,code=code,packet=packet,start=str(start),end=str(end)))
    protocol=dict(version=VERSION,dataset_id=identity,start=str(start),end=str(end),training_years=10,holdout_years=5,
        gates=["same EUR dates and initial capital","full 15-year PIT provenance","last five years withheld from fitting",
            "positive active CAGR and block-bootstrap lower bound","same policy with next-close fills and costs"],
        strategy_sha256=code,publication="RESEARCH_ONLY_NO_MODEL_ACTIVATION")
    if register:register(identity,protocol)
    audit=historical_audit(packet,start=start,end=end)
    if audit["blockers"]:
        return dict(version=VERSION,status="INSUFFICIENT_HISTORICAL_EVIDENCE",protocol=protocol,audit=audit,
            manager_wins=None,comparison=None,operational=False)
    from finding_alphas.portfolio.replay import replay_manager
    from finding_alphas.portfolio.frictions import FeeSchedule
    tariff=FeeSchedule(**packet["broker_tariff"]) if packet.get("broker_tariff") else None
    result=replay_manager(packet["snapshots"],packet["market"],benchmark=packet["benchmark"],
        start=start,end=end,universe_verified=True,max_sessions=4500,broker_tariff=tariff)
    comparison=compare_curves(result["curve"],packet["benchmark"])
    holdout=end.replace(year=end.year-5)
    test=compare_curves([r for r in result["curve"] if r["date"]>=str(holdout)],packet["benchmark"])
    wins=bool(result["execution_inputs_verified"] and not result["truncated"] and comparison.get("calendar_years",0)>=14.9
        and comparison.get("positive_lower_bound") and comparison["strategy"]["cagr"]>comparison["benchmark"]["cagr"]
        and test.get("calendar_years",0)>=4.9 and test.get("positive_lower_bound") and test["strategy"]["cagr"]>test["benchmark"]["cagr"])
    return dict(version=VERSION,status="RETROSPECTIVE_OUTPERFORMANCE_OBSERVED" if wins else "MANAGER_NOT_VALIDATED_AS_WINNER",
        protocol=protocol,audit=audit,comparison=comparison,holdout=test,trade_statistics=trade_statistics(result.get("events",[])),
        manager_wins=wins,replay=result,operational=False,
        comparison_basis="Net paper NAV after simulated realized-gain reserve vs net-dividend index before investor capital-gains tax",
        limitations=["El criterio es conservador frente al índice sin impuesto personal, pero no una fiscalidad idéntica.",
            "La política se registra hoy; un replay retrospectivo no reemplaza la validación futura ni el control de ensayos repetidos."])


def run_world_validation(db,providers, *, as_of=None):
    from .autonomy import load_archive
    stamp=as_of or now();end=stamp.date()-timedelta(days=1)
    snapshots,_,market,_=load_archive(db,as_of=stamp)
    key="world_benchmark:daily-v2:"+str(end)
    old=db.one("SELECT value FROM app_config WHERE key=%s",(key,))
    if old:benchmark_packet=old["value"]
    else:
        try:
            start,_=validation_window(end)
            rows=[];sources=[];currency=None
            cursor=start-timedelta(days=7)
            while cursor<=end:
                stop=min(end,cursor+timedelta(days=4*365))
                chunk,source=providers.history(WORLD_PROXY,"4y",as_of=stamp,start=cursor,end=stop)
                if source.get("granularity") not in {None,"1d"}:raise ValueError("Daily benchmark granularity required")
                rows.extend(chunk);sources.append(dict(start=str(cursor),end=str(stop),source=source))
                if currency is not None and source.get("currency")!=currency:raise ValueError("Benchmark currency changed")
                currency=source.get("currency");cursor=stop+timedelta(days=1)
            prices={str(r["at"].date()):float(r["adjusted_close"]) for r in rows
                if r.get("adjusted_close") and r["at"].date()<=end}
            benchmark_packet=dict(prices=prices,metadata=dict(index="MSCI_WORLD_NET_RETURN",kind="ETF_TRACKING_PROXY",
                symbol=WORLD_PROXY,currency=currency,source=source.get("source"),sha256=digest(prices),chunks=sources,
                retrieved_at=source.get("retrieved_at"),limitations="ETF ajustado; comisiones, tracking error y cierre de bolsa difieren del índice oficial"))
        except Exception as exc:benchmark_packet=dict(prices={},metadata=dict(status="SOURCE_UNAVAILABLE",reason=type(exc).__name__))
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",(key,Jsonb(benchmark_packet)))
    def register(identity,protocol):
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("world_validation_trial:"+identity,Jsonb(protocol|dict(registered_at=stamp.isoformat()))))
    report=validate_dataset(dict(snapshots=snapshots,market={s:p for s,p in market.items() if s!="ACWI"},
        benchmark=benchmark_packet["prices"],benchmark_metadata=benchmark_packet["metadata"]),end=end,register=register)
    report["as_of"]=stamp.isoformat()
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("world_validation:archive:"+report["protocol"]["dataset_id"],Jsonb(report)))
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()",
            (KEY,Jsonb(report)))
    return report
