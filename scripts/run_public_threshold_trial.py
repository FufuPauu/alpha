"""Fixed public-data experiment. Never certifies or promotes the live manager."""
from finding_alphas.runtime import configure_environment
configure_environment()

import argparse
from bisect import bisect_left
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import date,datetime,timedelta,timezone
import csv
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import numpy as np
from finding_alphas.adapters.providers import SEC_FACTS,sec_observations
from finding_alphas.config import ROOT,Settings
from finding_alphas.db import Jsonb,now
from finding_alphas.market_data.reconciliation import coherent_years
from finding_alphas.portfolio.adaptive_policy import BANDS
from finding_alphas.portfolio.mandate import REGION_LIMITS,STYLE_LIMITS
from finding_alphas.portfolio.policy import POLICY_VERSION
from finding_alphas.portfolio.replay import replay_manager
from finding_alphas.research.alphas import digest
from finding_alphas.research.context import research_scope
from finding_alphas.research.counterfactual import reconstruct_snapshot
from finding_alphas.research.security import security_identity
from finding_alphas.research.world_validation import compare_curves,validation_window
from finding_alphas.services import Services

# Fixed before data download, with no ranking by historical performance.
ISSUERS={"AAPL":(320193,"Technology","Consumer Electronics"),
    "MSFT":(789019,"Technology","Software - Infrastructure"),
    "IBM":(51143,"Technology","Information Technology Services"),
    "INTC":(50863,"Technology","Semiconductors"),
    "CSCO":(858877,"Technology","Communication Equipment"),
    "ORCL":(1341439,"Technology","Software - Infrastructure"),
    "KO":(21344,"Consumer Defensive","Beverages - Non-Alcoholic"),
    "PEP":(77476,"Consumer Defensive","Beverages - Non-Alcoholic"),
    "PG":(80424,"Consumer Defensive","Household & Personal Products"),
    "JNJ":(200406,"Healthcare","Drug Manufacturers - General"),
    "CVX":(93410,"Energy","Oil & Gas Integrated"),
    "WMT":(104169,"Consumer Defensive","Discount Stores")}
VERSION="public-threshold-trial-1"


def write_json(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str,allow_nan=False),encoding="utf-8")


def chunks(start,end):
    while start<=end:
        stop=min(end,start+timedelta(days=4*365));yield start,stop;start=stop+timedelta(days=1)


def chart_data(providers,symbol,start,end,output):
    target=output/(symbol.replace("^","")+".chart.json")
    if target.is_file():return json.loads(target.read_text(encoding="utf-8"))
    bars={};actions={};sources=[]
    for a,b in chunks(start,end):
        raw,meta,url,received=providers.chart(symbol,start=a,end=b,ttl=86400)
        if meta.get("dataGranularity")!="1d":raise ValueError("Daily chart required: "+symbol)
        if meta.get("currency") not in {"USD","EUR"}:raise ValueError("Unexpected chart currency")
        quotes=raw.get("indicators",{}).get("quote",[{}])[0]
        adjusted=raw.get("indicators",{}).get("adjclose",[{}])[0].get("adjclose",[])
        for i,t in enumerate(raw.get("timestamp",[])):
            d=str(datetime.fromtimestamp(t,timezone.utc).date())
            close=quotes.get("close",[])[i];adj=adjusted[i] if i<len(adjusted) else None
            volume=quotes.get("volume",[])[i]
            if d<=str(end) and close and adj and close>0 and adj>0:bars[d]=dict(close=close,adjusted=adj,volume=volume)
        for kind in ("splits","dividends"):
            for key,event in (raw.get("events",{}).get(kind) or {}).items():
                actions[kind+":"+key]=event|dict(kind=kind,day=str(datetime.fromtimestamp(event["date"],timezone.utc).date()))
        sources.append(dict(url=url,start=str(a),end=str(b),retrieved_at=received.isoformat()))
    result=dict(symbol=symbol,currency=meta["currency"],bars=bars,actions=list(actions.values()),sources=sources)
    write_json(target,result);return result


def prior_value(values,day,max_age=7):
    days=sorted(values);i=bisect_left(days,str(day))-1
    if i<0 or (day-date.fromisoformat(days[i])).days>max_age:return None,None
    return values[days[i]],days[i]


def raw_split_factor(actions,day):
    product=1.
    for event in actions:
        if event["kind"]=="splits" and event["day"]>day:
            product*=event["numerator"]/event["denominator"]
    return product


def historical_shares(facts,actions,cutoff,session):
    entries=facts.get("facts",{}).get("dei",{}).get("EntityCommonStockSharesOutstanding",{}).get("units",{}).get("shares",[])
    known=[r for r in entries if r.get("filed") and r.get("end") and r["filed"]<=str(cutoff) and r["end"]<=str(cutoff) and r.get("val",0)>0]
    if not known:return None
    r=max(known,key=lambda r:(r["end"],r["filed"]))
    if (session-date.fromisoformat(r["end"])).days>550:return None
    count=r["val"]
    for e in actions:
        if e["kind"]=="splits" and r["end"]<e["day"]<=str(session):count*=e["numerator"]/e["denominator"]
    return dict(value=count,available_at=r["filed"]+"T00:00:00+00:00",measurement_date=r["end"],accession=r.get("accn"))


def compact(snapshot):
    out=dict(snapshot)
    out.pop("qualitative_context",None)
    out["annual"]=[{k:y[k] for k in ("period_end","published_on","values","balance")} for y in snapshot["annual"]]
    return out


def run(output, *, end,rebalance=21):
    output.mkdir(parents=True,exist_ok=True);inputs=output/"inputs";inputs.mkdir(exist_ok=True)
    service=Services(Settings());service.db.pool.open(wait=True)
    try:
        filters=service.ledger.filters();start,_=validation_window(end);warm=start-timedelta(days=810)
        protocol=dict(version=VERSION,registered_at=now().isoformat(),start=str(start),end=str(end),
            initial_cents=2500000,filters=filters,bands=BANDS,policy=POLICY_VERSION,region_limits=REGION_LIMITS,style_limits=STYLE_LIMITS,
            intended_symbols=list(ISSUERS),selection="Predetermined current surviving US issuers; NOT a historical global universe",
            rebalance_sessions=rebalance,benchmark="IWDA.AS",benchmark_kind="ETF_TRACKING_PROXY",
            source_sha256={str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in
                [Path(__file__),*sorted((ROOT/"src/finding_alphas/portfolio").glob("*.py")),*sorted((ROOT/"src/finding_alphas/research").glob("*.py"))]},
            assumptions=["Fixed current sector/country mapping assumed stable; historical classification unverified",
                "SEC facts use only filings from the preceding date, including original reported share counts",
                "Yahoo split-adjusted Close reconstructed with recorded splits; other corporate actions unverified",
                "USD quotes use prior official daily FX: ECB preferred, Federal Reserve DEXUSEU fallback if ECB coverage fails; DGS10 uses an assumed two-day release lag, not ALFRED vintages",
                "Dividend amounts reverse future splits; payment date assumed ex-date +30 calendar days",
                "No archived macro/news narrative; current expert bands use observed accounting/valuation context without macro",
                "Historical local beta estimated over a trailing 800-calendar-day window; differs from unavailable vendor beta vintages",
                "No model activation or real/paper orders; existing account, trades and research remain unchanged"])
        protocol_path=output/"protocol.json"
        if protocol_path.exists():
            old=json.loads(protocol_path.read_text(encoding="utf-8"))
            for key in ("filters","bands","intended_symbols","rebalance_sessions","source_sha256"):
                if old[key]!=json.loads(json.dumps(protocol[key])):raise ValueError("Protocol changed: use a new output directory")
            protocol=old
        else:write_json(protocol_path,protocol)
        print(json.dumps(dict(stage="REGISTERED",output=str(output),symbols=list(ISSUERS),start=str(start),end=str(end))),flush=True)
        fx_file=inputs/"USD-EUR.json"
        if fx_file.exists():fx_packet=json.loads(fx_file.read_text(encoding="utf-8"))
        else:
            source="https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.csv"
            raw=service.providers.http.get("ecb",source,ttl=86400,max_bytes=4_000_000)
            rates={}
            for r in csv.DictReader(StringIO(raw.body.decode("utf-8-sig")),skipinitialspace=True):
                try:
                    d=date.fromisoformat(r["Date"]);rate=float(r["USD"])
                    if warm-timedelta(days=20)<=d<=end and rate>0:rates[str(d)]=1/rate
                except (ValueError,KeyError):continue
            fallback=None
            if len(rates)<15*225:
                fallback=dict(source=source,status="INSUFFICIENT_REQUESTED_COVERAGE",observations=len(rates))
                source="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXUSEU"
                raw=service.providers.http.get("fred_public","https://fred.stlouisfed.org/graph/fredgraph.csv",params=dict(id="DEXUSEU"),ttl=21600,max_bytes=2_000_000)
                rates={}
                for r in csv.DictReader(StringIO(raw.body.decode("utf-8-sig"))):
                    try:
                        d=date.fromisoformat(r.get("observation_date") or r["DATE"]);rate=float(r["DEXUSEU"])
                        if warm-timedelta(days=20)<=d<=end and .5<rate<2:rates[str(d)]=1/rate
                    except (ValueError,KeyError):continue
                if len(rates)<15*225:raise ValueError("Official FX historical coverage missing")
            fx_packet=dict(rates=rates,source=source,retrieved_at=raw.retrieved_at.isoformat(),fallback=fallback);write_json(fx_file,fx_packet)
        fx_raw=fx_packet["rates"]
        yield_file=inputs/"DGS10.json"
        if yield_file.exists():treasury=json.loads(yield_file.read_text(encoding="utf-8"))
        else:
            raw=service.providers.http.get("fred_public","https://fred.stlouisfed.org/graph/fredgraph.csv",params=dict(id="DGS10"),ttl=21600,max_bytes=2_000_000)
            values={}
            for r in csv.DictReader(StringIO(raw.body.decode("utf-8-sig"))):
                try:values[r.get("observation_date") or r["DATE"]]=float(r["DGS10"])/100
                except (ValueError,KeyError):continue
            treasury=dict(values=values,source="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10",retrieved_at=raw.retrieved_at.isoformat())
            write_json(yield_file,treasury)
        spy=chart_data(service.providers,"SPY",warm,end,inputs)
        world=chart_data(service.providers,"IWDA.AS",warm,end,inputs)
        benchmark={d:r["adjusted"] for d,r in world["bars"].items() if str(start)<=d<=str(end)}
        collected={};failures={}
        def collect(symbol):
            cik=ISSUERS[symbol][0];target=inputs/(symbol+".facts.json")
            if target.exists():facts=json.loads(target.read_text(encoding="utf-8"))
            else:
                facts=service.providers.http.get("sec",f"{SEC_FACTS}/CIK{cik:010}.json",ttl=86400).json()
                if int(facts.get("cik",0))!=cik:raise ValueError("Issuer mismatch")
                write_json(target,facts)
            return dict(facts=facts,chart=chart_data(service.providers,symbol,warm,end,inputs))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs={pool.submit(collect,s):s for s in ISSUERS}
            for future in as_completed(jobs):
                symbol=jobs[future]
                try:collected[symbol]=future.result();print(json.dumps(dict(stage="COLLECTED",symbol=symbol,bars=len(collected[symbol]["chart"]["bars"]))),flush=True)
                except Exception as exc:failures[symbol]=dict(type=type(exc).__name__,reason=str(exc));print(json.dumps(dict(stage="SOURCE_FAILED",symbol=symbol,error=type(exc).__name__)),flush=True)
        if failures:
            write_json(output/"source-failures.json",failures)
            raise ValueError("Fixed universe incomplete; no silent substitution or selection by returns")
        market={}
        for symbol,data in collected.items():
            execution={};research={};fx={};volume={};actions=[]
            chart=data["chart"]
            for d,r in sorted(chart["bars"].items()):
                rate,_=prior_value(fx_raw,date.fromisoformat(d))
                if not rate:continue
                factor=raw_split_factor(chart["actions"],d)
                execution[d]=r["close"]*factor*rate;research[d]=r["adjusted"]*rate;fx[d]=rate
                volume[d]=r["volume"]/factor if r["volume"] is not None else None
            for e in chart["actions"]:
                if not str(start)<=e["day"]<=str(end):continue
                if e["kind"]=="splits":actions.append(dict(id=symbol+":"+str(e["date"]),kind="SPLIT",effective_at=e["day"],numerator=e["numerator"],denominator=e["denominator"]))
                else:
                    rate,_=prior_value(fx_raw,date.fromisoformat(e["day"]))
                    if rate:actions.append(dict(id=symbol+":"+str(e["date"]),kind="DIVIDEND",effective_at=e["day"],
                        amount_eur=e["amount"]*raw_split_factor(chart["actions"],e["day"])*rate,
                        payment_at=str(date.fromisoformat(e["day"])+timedelta(days=30))))
            market[symbol]=dict(execution_prices=execution,research_prices=research,execution_fx=fx,volume=volume,quotation_currency="USD",
                local_beta_benchmark={d:r["adjusted"] for d,r in spy["bars"].items()},local_beta_benchmark_currency="USD",
                actions=actions,execution_basis="RECONSTRUCTED_FROM_PROVIDER_SPLIT_BASIS_UNVERIFIED",corporate_actions_complete=False)
        sessions=sorted(set().union(*(set(p["execution_prices"]) for p in market.values())))
        sessions=[d for d in sessions if str(start)<=d<=str(end)]
        reviews=sessions[::rebalance];snapshots=[];rejected=Counter();missing=Counter();eligible=Counter();blockers=Counter();cases=Counter()
        snapshot_file=output/"reconstructed-signals.jsonl.gz"
        with gzip.open(snapshot_file,"wt",encoding="utf-8") as saved:
            for i,d in enumerate(reviews):
                session=date.fromisoformat(d);cutoff=session-timedelta(days=1);stamp=d+"T23:59:59.999999+00:00"
                rate,rate_day=prior_value(treasury["values"],session-timedelta(days=1))
                for symbol,data in collected.items():
                    if d not in market[symbol]["execution_prices"]:rejected["NO_SESSION_PRICE"]+=1;continue
                    cik,sector,industry=ISSUERS[symbol];source=f"{SEC_FACTS}/CIK{cik:010}.json"
                    annual=coherent_years(sec_observations(data["facts"],cutoff,source),"USD")[:8]
                    shares=historical_shares(data["facts"],data["chart"]["actions"],cutoff,session)
                    if not shares:rejected["HISTORICAL_SHARE_COUNT_MISSING"]+=1;continue
                    if rate is None:rejected["HISTORICAL_YIELD_MISSING"]+=1;continue
                    profile=dict(quoteType="EQUITY",industry=industry,sector=sector)
                    scope=research_scope(profile,sector)
                    # The stable sector mapping is an explicit pilot assumption,
                    # not falsely labelled as a verified historical vendor record.
                    identity=dict(symbol=symbol,name=data["facts"].get("entityName",symbol),cik=cik,country="US",reporting_currency="USD",quote_currency="USD",
                        sector_key=scope["sector_key"],research_scope=scope,security_identity=security_identity(symbol,profile,{}),
                        available_at="2009-01-01T00:00:00+00:00",classification_basis="ASSUMED_STABLE_CURRENT_MAPPING_UNVERIFIED")
                    row=dict(as_of=stamp,identity=identity,shares=shares,annual=annual,
                        riskfree=dict(rate=rate,date=rate_day,currency="USD",source=treasury["source"],available_at=str(date.fromisoformat(rate_day)+timedelta(days=2))+"T00:00:00+00:00"))
                    try:snapshot=reconstruct_snapshot(row,market,filters,include_diagnostics=False)
                    except (ValueError,TypeError,KeyError) as exc:rejected[str(exc)]+=1;continue
                    signal=snapshot["selection_evidence"]
                    cases[symbol]+=1
                    if signal["eligible"]:eligible[symbol]+=1
                    blockers.update(signal["blockers"])
                    missing.update(c["code"] for c in signal["checks"] if c["state"]=="MISSING")
                    snapshot=compact(snapshot);snapshots.append(snapshot)
                    saved.write(json.dumps(snapshot,default=str,allow_nan=False)+"\n")
                if i%12==0:print(json.dumps(dict(stage="RECONSTRUCTING",review=i+1,total=len(reviews),date=d,snapshots=len(snapshots),eligible=sum(eligible.values()),rejected=sum(rejected.values()))),flush=True)
        write_json(output/"input-manifest.json",dict(protocol_sha256=digest(protocol),
            files={p.name:sha256(p.read_bytes()).hexdigest() for p in inputs.iterdir() if p.is_file()},
            reconstructed_sha256=sha256(snapshot_file.read_bytes()).hexdigest(),snapshots=len(snapshots),rejected=dict(rejected)))
        print(json.dumps(dict(stage="REPLAY",snapshots=len(snapshots),sessions=len(sessions),eligible=sum(eligible.values()))),flush=True)
        replay=replay_manager(snapshots,market,start=start,end=end,benchmark=benchmark,rebalance_every=rebalance,max_sessions=4500,universe_verified=False)
        comparison=compare_curves(replay["curve"],benchmark)
        last_five=end.replace(year=end.year-5)
        holdout=compare_curves([r for r in replay["curve"] if r["date"]>=str(last_five)],benchmark)
        compared=comparison.get("status")=="DESCRIPTIVE_COMPARISON"
        result=dict(version=VERSION,status="EXPLORATORY_COMPARISON_COMPLETED" if compared else "INSUFFICIENT_REPLAY_OUTPUT",
            as_of=now().isoformat(),protocol=protocol,scope="FIXED_SURVIVING_US_SAMPLE_CURRENT_MATHEMATICAL_RULES_MONTHLY_REVIEW",
            manager_wins=None,full_manager_validated=False,
            sample_outperformed=bool(comparison["strategy"]["cagr"]>comparison["benchmark"]["cagr"]) if compared else None,
            comparison=comparison,last_five_years=holdout,eligible_reviews=dict(eligible),reconstructed_reviews=dict(cases),
            rejected_inputs=dict(rejected),blockers=dict(blockers),missing_criteria=dict(missing),
            operations=Counter(e["kind"] for e in replay["events"]),
            average_equity_weight=float(np.mean([r["equity_cents"]/r["net_nav_cents"] for r in replay["curve"]])) if replay["curve"] else None,
            replay=replay,limitations=["Muestra de doce supervivientes de EE. UU.; no universo global histórico con deslistadas.",
                "Comparación contra ETF acumulativo IWDA en EUR, no serie oficial de MSCI.",
                "Revisión cada 21 sesiones; no reproduce el gestor diario/intradía ni su aprendizaje futuro.",
                "Fechas originales de cuentas SEC filtradas; el archivo actual puede omitir versiones históricas retiradas.",
                "Sectores asumidos constantes, precios reconstruidos, acciones corporativas no estándar y pago de dividendos sin conciliación independiente.",
                "Tipo histórico de descarga actual, retraso de publicación supuesto y ausencia de macro/noticias archivadas.",
                "NAV neto de reserva fiscal frente a ETF antes de impuesto personal; fiscalidad no idéntica.",
                "No demuestra alpha, ni autoriza nuevas compras, ni se usa para promover modelos."])
        write_json(output/"result.json",result)
        with (output/"curve.csv").open("w",newline="",encoding="utf-8") as handle:
            writer=csv.DictWriter(handle,fieldnames=list(replay["curve"][0]) if replay["curve"] else ["date"]);writer.writeheader();writer.writerows(replay["curve"])
        summary={k:v for k,v in result.items() if k!="replay"};summary["artifact"]=str((output/"result.json").relative_to(ROOT))
        service.db.execute("INSERT INTO app_config(key,value) VALUES('threshold_trial:current',%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()",(Jsonb(summary),))
        print(json.dumps(dict(stage="COMPLETED",status=result["status"],sample_outperformed=result["sample_outperformed"],comparison=comparison,
            operations=dict(result["operations"]),average_equity_weight=result["average_equity_weight"],output=str(output))),flush=True)
        return result
    finally:service.db.pool.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True);parser.add_argument("--end",type=date.fromisoformat,default=date(2026,11,25))
    args=parser.parse_args()
    run(args.output.resolve(),end=args.end)
