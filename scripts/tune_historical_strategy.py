"""Bounded offline valuation experiment on the existing public-data pilot.

Run from the repository root with python -m scripts.tune_historical_strategy.
The --inputs directory contains cached charts, SEC facts, FX and Treasury data.
"""
from finding_alphas.runtime import configure_environment
configure_environment()

import argparse
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
import json
import gzip
from pathlib import Path

import numpy as np
import psycopg

from finding_alphas.config import Settings
from finding_alphas.db import now
from finding_alphas.portfolio.policy import DEFAULT_FILTERS
from finding_alphas.portfolio.replay import replay_manager
from finding_alphas.research.alphas import digest
from finding_alphas.research.counterfactual import reconstruct_snapshot
from finding_alphas.research.valuation import ModelInputs
from finding_alphas.research.world_validation import compare_curves, trade_statistics, validation_window
from scripts.run_public_threshold_trial import ISSUERS, historical_shares, prior_value, raw_split_factor
from finding_alphas.adapters.providers import SEC_FACTS, sec_observations
from finding_alphas.market_data.reconciliation import coherent_years
from finding_alphas.research.context import research_scope
from finding_alphas.research.security import security_identity


def write(path, value):
    path.write_text(json.dumps(value,indent=2,default=str,allow_nan=False),encoding="utf-8")


def cached_market(inputs, start, end):
    fx=json.loads((inputs/"USD-EUR.json").read_text(encoding="utf-8"))["rates"]
    spy=json.loads((inputs/"SPY.chart.json").read_text(encoding="utf-8"))
    world=json.loads((inputs/"IWDA.AS.chart.json").read_text(encoding="utf-8"))
    benchmark={day:row["adjusted"] for day,row in world["bars"].items() if str(start)<=day<=str(end)}
    market, collected={},{}
    for symbol in ISSUERS:
        chart=json.loads((inputs/(symbol+".chart.json")).read_text(encoding="utf-8"))
        facts=json.loads((inputs/(symbol+".facts.json")).read_text(encoding="utf-8"))
        prices, research, rates, volume, actions={}, {}, {}, {}, []
        for day,row in chart["bars"].items():
            rate,_=prior_value(fx,date.fromisoformat(day))
            if rate is None:
                continue
            factor=raw_split_factor(chart["actions"],day)
            prices[day]=row["close"]*factor*rate
            research[day]=row["adjusted"]*rate
            rates[day]=rate
            volume[day]=row["volume"]/factor if row["volume"] is not None else None
        for event in chart["actions"]:
            if not str(start)<=event["day"]<=str(end):
                continue
            item=dict(id=symbol+":"+str(event["date"]),effective_at=event["day"])
            if event["kind"]=="splits":
                actions.append(item|dict(kind="SPLIT",numerator=event["numerator"],denominator=event["denominator"]))
            else:
                rate,_=prior_value(fx,date.fromisoformat(event["day"]))
                if rate:
                    actions.append(item|dict(kind="DIVIDEND",
                        amount_eur=event["amount"]*raw_split_factor(chart["actions"],event["day"])*rate,
                        payment_at=str(date.fromisoformat(event["day"])+timedelta(days=30))))
        market[symbol]=dict(execution_prices=prices,research_prices=research,execution_fx=rates,
            volume=volume,quotation_currency="USD",actions=actions,
            local_beta_benchmark={d:r["adjusted"] for d,r in spy["bars"].items()},
            local_beta_benchmark_currency="USD",execution_basis="RECONSTRUCTED_UNVERIFIED",
            corporate_actions_complete=False)
        collected[symbol]=dict(facts=facts,chart=chart)
    return market,benchmark,collected


def run(args):
    start,end=validation_window(args.end)
    destination=args.output.resolve()
    destination.mkdir(parents=True,exist_ok=False)
    inputs=args.inputs.resolve()
    with psycopg.connect(Settings().dsn,connect_timeout=5) as db:
        db.read_only=True
        filters_row=db.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
    filters=filters_row[0] if filters_row else DEFAULT_FILTERS
    # Fixed candidates, fixed development criterion, registered before reconstruction.
    candidates={
        "CURRENT":ModelInputs(discount_mode="AUTO"),
        "ERP_PLUS_ONE_POINT":ModelInputs(discount_mode="AUTO",equity_risk_premium=.06),
        "FIVE_YEAR_EXPLICIT_DCF":ModelInputs(discount_mode="AUTO",years=5)}
    boundary=end.replace(year=end.year-5)
    validation_start=boundary.replace(year=boundary.year-3)
    protocol=dict(registered_at=now().isoformat(),start=str(start),end=str(end),
        validation_start=str(validation_start),test_start=str(boundary),filters=filters,
        candidates={name:vars(model) for name,model in candidates.items()},
        selection="Highest validation Sharpe at assumed zero risk-free, minimum five sales and 253 common dates",
        inputs={p.name:sha256(p.read_bytes()).hexdigest() for p in inputs.iterdir() if p.is_file()},
        code_sha256=digest({str(p):sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path("src/finding_alphas").rglob("*.py"))}),
        runner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        scope="TWELVE_CURRENT_SURVIVING_US_ISSUERS_MONTHLY_RULES",
        limitations=["Universo de supervivientes y referencia ETF IWDA en EUR",
            "Precios, clasificación, fechas de dividendos y datos originales parcialmente aproximados",
            "Tres candidatos diseñados en 2026 sobre datos retrospectivos ya consultados",
            "La selección usa el segmento anterior al test, pero este historial requiere confirmación futura",
            "El aprendizaje neuronal e intradía operativo requiere su propio replay con entradas históricas"],
        operational=False)
    write(destination/"protocol.json",protocol)
    market,benchmark,collected=cached_market(inputs,start,end)
    treasury=json.loads((inputs/"DGS10.json").read_text(encoding="utf-8"))
    sessions=sorted({day for packet in market.values() for day in packet["execution_prices"]
                     if str(start)<=day<=str(end)})
    review_dates=sessions[::21]
    snapshots={name:[] for name in candidates}
    failures={name:Counter() for name in candidates}
    for index,day in enumerate(sessions[::21]):
        session=date.fromisoformat(day);cutoff=session-timedelta(days=1)
        rate,rate_day=prior_value(treasury["values"],session-timedelta(days=1))
        for symbol,data in collected.items():
            if day not in market[symbol]["execution_prices"] or rate is None:
                continue
            cik,sector,industry=ISSUERS[symbol]
            annual=coherent_years(sec_observations(data["facts"],cutoff,f"{SEC_FACTS}/CIK{cik:010}.json"),"USD")[:8]
            shares=historical_shares(data["facts"],data["chart"]["actions"],cutoff,session)
            if not shares:
                for name in candidates:
                    failures[name]["MISSING_HISTORICAL_SHARES"]+=1
                continue
            profile=dict(quoteType="EQUITY",industry=industry,sector=sector)
            scope=research_scope(profile,sector)
            row=dict(as_of=day+"T23:59:59.999999+00:00",annual=annual,shares=shares,
                identity=dict(symbol=symbol,name=data["facts"].get("entityName",symbol),cik=cik,
                    country="US",reporting_currency="USD",quote_currency="USD",sector_key=scope["sector_key"],
                    research_scope=scope,security_identity=security_identity(symbol,profile,{}),
                    available_at="2009-01-01T00:00:00+00:00"),
                riskfree=dict(rate=rate,date=rate_day,currency="USD",source=treasury["source"],
                    available_at=str(date.fromisoformat(rate_day)+timedelta(days=2))+"T00:00:00+00:00"))
            for name,model in candidates.items():
                try:
                    snapshots[name].append(reconstruct_snapshot(row,market,filters,model=model,include_diagnostics=False))
                except (ValueError,KeyError,TypeError) as exc:
                    failures[name][str(exc)]+=1
        if index%12==0:
            print(json.dumps(dict(stage="RECONSTRUCTING",review=index,total=len(sessions[::21]),
                snapshots={name:len(rows) for name,rows in snapshots.items()})),flush=True)
    results={}
    for name,rows in snapshots.items():
        with gzip.open(destination/(name+"-signals.json.gz"),"wt",encoding="utf-8") as saved:
            json.dump(rows,saved,default=str,allow_nan=False)
    # Select without evaluating the final five years.
    for name,rows in snapshots.items():
        replay=replay_manager(rows,market,benchmark=benchmark,start=validation_start,
            end=boundary-timedelta(days=1),review_dates=review_dates)
        comparison=compare_curves(replay["curve"],benchmark)
        trades=trade_statistics(replay["events"])
        results[name]=dict(validation=comparison,validation_trades=trades,reconstruction_failures=dict(failures[name]),
            reconstructed=len(rows),eligible=sum(s["selection_evidence"]["eligible"] for s in rows),
            validation_decision_audit=replay["decision_audit"])
        print(json.dumps(dict(stage="VALIDATION",name=name,trades=trades["sales"])),flush=True)
    admissible=[name for name,result in results.items() if result["validation_trades"]["sales"]>=5
                and result["validation"].get("strategy",{}).get("sharpe") is not None]
    winner=max(admissible,key=lambda name:results[name]["validation"]["strategy"]["sharpe"]) if admissible else None
    write(destination/"selection.json",dict(chosen=winner,development=results,
        reason="VALIDATION_SHARPE" if winner else "INSUFFICIENT_EVALUABLE_SALES"))
    # The current strategy is always reported. Challenger holdout runs only after selection is saved.
    for name in dict.fromkeys(["CURRENT"]+([winner] if winner else [])):
        replay=replay_manager(snapshots[name],market,benchmark=benchmark,start=start,end=end,review_dates=review_dates)
        results[name].update(full_comparison=compare_curves(replay["curve"],benchmark),
            full_trade_statistics=trade_statistics(replay["events"]),full_decision_audit=replay["decision_audit"])
        write(destination/(name+"-replay.json"),replay)
        test_replay=replay_manager(snapshots[name],market,benchmark=benchmark,start=boundary,
            end=end,review_dates=review_dates)
        results[name]["test"]=compare_curves(test_replay["curve"],benchmark)
        results[name]["test_trades"]=trade_statistics(test_replay["events"])
    report=dict(protocol=protocol,chosen=winner,results=results,full_manager_validated=False,
        manager_wins=None,model_promotion="PENDING_VERIFIED_UNIVERSE_EXECUTION_AND_FORWARD_EVIDENCE")
    write(destination/"result.json",report)
    print(json.dumps(dict(stage="COMPLETED",chosen=winner,output=str(destination))),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--end",type=date.fromisoformat,required=True)
    run(parser.parse_args())
