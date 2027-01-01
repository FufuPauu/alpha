"""Read-only current-decision Monte Carlo, with more than 10,000 paths per action."""
from finding_alphas.runtime import configure_environment
configure_environment()

import argparse
from copy import deepcopy
from datetime import date,datetime
from decimal import Decimal
import json
from pathlib import Path
import time

import numpy as np
import psycopg
from psycopg.rows import dict_row

from finding_alphas.config import Settings,ROOT
from finding_alphas.db import now
from finding_alphas.research.alphas import digest
from finding_alphas.portfolio.capital import trade_amount,position_capital
from finding_alphas.portfolio.ledger import sale_lots,tax_scenario,taxable_profits,MIN_PURCHASE_CENTS
from finding_alphas.portfolio.actions import dividend_receivables
from finding_alphas.portfolio.policy import evaluate,region_of,REGION_LIMITS,STYLE_LIMITS
from finding_alphas.portfolio.opportunities import purchase_opportunity
from finding_alphas.portfolio.allocation import score,INDIVIDUAL_LIMIT,MAX_EQUITY_WEIGHT,SECTOR_LIMIT,Candidate
from finding_alphas.portfolio.shadow import common_return_scenarios
from finding_alphas.portfolio.forward_mc import (
    fit_market_risk,market_paths,evaluate_alternatives,TRANSITION,
    VOLATILITY_MULTIPLIERS,DRIFT_SHOCKS,DEFAULT_HAZARDS)


def write(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,default=str,allow_nan=False),encoding="utf-8")


def inputs():
    stamp=now()
    with psycopg.connect(Settings().dsn,row_factory=dict_row,connect_timeout=5) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        account=db.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        filters=db.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()["value"]
        symbols=[r["symbol"] for r in db.execute("SELECT DISTINCT symbol FROM paper_lot ORDER BY symbol")]
        profits=taxable_profits(db)
        rights=dividend_receivables(db)
        records=[]
        for symbol in symbols:
            lots=sale_lots(db,symbol)
            capital=position_capital(db,symbol,lots)
            mark=db.execute("SELECT document FROM paper_mark WHERE symbol=%s",(symbol,)).fetchone()["document"]
            snapshot=db.execute("SELECT snapshot FROM analysis WHERE symbol=%s ORDER BY as_of DESC LIMIT 1",(symbol,)).fetchone()["snapshot"]
            capture=db.execute("SELECT id,at,document FROM evaluation_capture WHERE symbol=%s ORDER BY at DESC LIMIT 1",(symbol,)).fetchone()
            if not capture or capture["document"].get("base_currency")!="EUR":
                raise ValueError("Histórico EUR pendiente para "+symbol)
            last=db.execute("SELECT at,kind FROM paper_event WHERE symbol=%s AND kind IN ('BUY','SELL') ORDER BY at DESC,id DESC LIMIT 1",(symbol,)).fetchone()
            records.append(dict(symbol=symbol,units=sum(l["units"] for l in lots),
                cost_basis_eur=sum(l["cost_cents"] for l in lots)/100,
                unit_eur=float(mark["unit_eur"]),mark=mark,snapshot=snapshot,
                history=capture["document"]["prices"],capture_id=capture["id"],capture_at=capture["at"],
                capital=capital,last_trade=last,last_purchase_eur=lots[-1]["cost_cents"]/100/lots[-1]["units"],
                style=lots[0]["style"],region=lots[0]["region"]))
    # Archived daily EUR ETF total-return series. Reference coverage is reported.
    chart=json.loads((ROOT/"output/experiments/thresholds-20261126-fixed-v3/inputs/IWDA.AS.chart.json").read_text(encoding="utf-8"))
    if chart["currency"]!="EUR":
        raise ValueError("Benchmark EUR pendiente")
    return dict(as_of=stamp.isoformat(),account=account,filters=filters,profits=profits,
        receivables_cents=rights,positions=records,benchmark=chart)


def decisions(packet):
    account=packet["account"];positions=packet["positions"]
    symbols=[row["symbol"] for row in positions]+["IWDA.AS"]
    units=[row["units"] for row in positions]+[0]
    basis=[row["cost_basis_eur"] for row in positions]+[0.]
    prices=[row["unit_eur"] for row in positions]+[1.]
    cash=account["cash_cents"]/100+packet["receivables_cents"]/100
    reserve=account["reserve_cents"]/100
    nav=cash+float(np.dot(units,prices))-reserve
    baseline=dict(id="HOLD_CURRENT",units=units,cost_basis_eur=basis,cash_eur=cash)
    alternatives=[baseline];checks={}
    year=date.fromisoformat(packet["as_of"][:10]).year
    def extra_tax(gain):
        proposed=deepcopy(packet["profits"])
        proposed[year]=proposed.get(year,0)+max(0,gain)
        return (tax_scenario(proposed)-tax_scenario(packet["profits"]))/100
    for i,row in enumerate(positions):
        alternative=deepcopy(baseline)
        _,gross,fee=trade_amount(Decimal(str(prices[i])),units[i],is_buy=False)
        alternative.update(id="CLOSE_"+row["symbol"],cash_eur=cash+(gross-fee)/100,
            extra_reserve_eur=extra_tax(gross-fee-round(basis[i]*100)))
        alternative["units"][i]=0;alternative["cost_basis_eur"][i]=0
        alternatives.append(alternative)
        snapshot=row["snapshot"];signal=score(snapshot,float(snapshot["quote"]["price"]))
        screen=evaluate(snapshot,packet["filters"],clock=lambda:datetime.fromisoformat(packet["as_of"]))
        opportunity=purchase_opportunity(snapshot,signal,held=True,eligible=screen["eligible"],
            funded=row["capital"]["state"]=="FUNDED",last_trade=row["last_trade"],
            last_purchase_unit_eur=row["last_purchase_eur"],unit_eur=row["unit_eur"]) if signal else {"allowed":False}
        reasons=[r["code"] for r in screen["reasons"]]
        reasons+=opportunity.get("reasons",[]) if not opportunity["allowed"] else []
        quantity=int(np.ceil(MIN_PURCHASE_CENTS/(row["unit_eur"]*100)))
        _,gross,fee=trade_amount(Decimal(str(prices[i])),quantity,is_buy=True)
        cost=gross+fee;new_nav=nav-(cost/100-quantity*prices[i])
        grouped=lambda key:value_sum(positions,prices,units,key,row[key])
        sector=snapshot.get("sector","").casefold()
        sector_value=sum(u*p for other,u,p in zip(positions,units,prices)
                         if other["snapshot"].get("sector","").casefold()==sector)
        if account["cash_cents"]/100-reserve-cost/100<(1-MAX_EQUITY_WEIGHT)*new_nav:reasons.append("CASH_FLOOR")
        if (units[i]+quantity)*prices[i]>INDIVIDUAL_LIMIT*new_nav:reasons.append("POSITION_LIMIT")
        if grouped("region")+quantity*prices[i]>REGION_LIMITS[row["region"]]*new_nav:reasons.append("REGION_LIMIT")
        if grouped("style")+quantity*prices[i]>STYLE_LIMITS[row["style"]]*new_nav:reasons.append("STYLE_LIMIT")
        if sector and sector_value+quantity*prices[i]>SECTOR_LIMIT*new_nav:reasons.append("SECTOR_LIMIT")
        liquidity=(snapshot.get("metrics") or {}).get("daily_turnover_eur") or 0
        if cost/100>.01*liquidity:reasons.append("LIQUIDITY")
        if opportunity.get("max_additional_weight") is not None and quantity*prices[i]>new_nav*opportunity["max_additional_weight"]:
            reasons.append("DIP_TRANCHE")
        checks[row["symbol"]]=dict(addition_screen_passed=not reasons,reasons=reasons,
            current_signal=signal,quantity=quantity)
        if not reasons:
            alternative=deepcopy(baseline)
            alternative.update(id="ADD_MINIMUM_"+row["symbol"],cash_eur=cash-cost/100)
            alternative["units"][i]+=quantity
            alternative["cost_basis_eur"][i]+=cost/100
            alternatives.append(alternative)
    return symbols,prices,nav,reserve,alternatives,checks


def value_sum(positions,prices,units,key,value):
    return sum(p*u for row,p,u in zip(positions,prices,units) if row[key]==value)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--draws",type=int,default=12000)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    packet=inputs();write(args.output/"inputs.json",packet)
    symbols,prices,nav,reserve,alternatives,checks=decisions(packet)
    series={row["symbol"]:{date.fromisoformat(day):price for day,price in row["history"].items()}
            for row in packet["positions"]}
    series["IWDA.AS"]={date.fromisoformat(day):row["adjusted"] for day,row in packet["benchmark"]["bars"].items()}
    assets=[Candidate(symbol,"USA","VALUE",0,.1,0) for symbol in symbols]
    intervals,returns=common_return_scenarios(assets,series,limit=500)
    frequency=len(intervals)/((intervals[-1][1]-intervals[0][0]).days/365.25)
    risk=fit_market_risk(returns,sessions_per_year=frequency)
    protocol=dict(as_of=packet["as_of"],end="2032-11-28",horizon_years=6,draws_per_alternative=args.draws,
        alternatives=len(alternatives),seed=113,initial_net_nav_eur=nav,symbols=symbols,
        covariance_sessions=len(intervals),covariance_first=str(intervals[0][0]),covariance_last=str(intervals[-1][1]),
        covariance_annualization=frequency,input_id=digest(packet),filters=packet["filters"],
        annual_drift_scenarios=[0.,.06,.10],cash_return=0.,
        regime_transition=TRANSITION.tolist(),volatility_multipliers=VOLATILITY_MULTIPLIERS.tolist(),
        annual_drift_shocks=DRIFT_SHOCKS.tolist(),annual_default_hazards=DEFAULT_HAZARDS.tolist(),
        common_drift_uncertainty=.025,asset_drift_uncertainty=.02,
        comparison="COMMON_RANDOM_NUMBERS_FOR_CURRENT_DECISIONS",
        full_future_manager_simulated=False,operational=False,
        limitations=["Se comparan decisiones actuales sobre las diez posiciones, con 12.000 futuros por alternativa.",
            "Las decisiones futuras de descubrimiento, valoración, aprendizaje y negociación del gestor quedan pendientes de un modelo conjunto.",
            "Transiciones de régimen, medias, incertidumbre y hazards son supuestos de estrés.",
            "Históricos de dos años para covarianza. El resultado depende de la muestra y de los supuestos.",
            "Retornos totales ajustados con dividendos reinvertidos. Fiscalidad y costes se aproximan al liquidar al final.",
            "Valoración mensual del drawdown. Nuevos aportes, inflación y rendimiento del efectivo se suponen cero.",
            "Frecuencias del modelo y precisión numérica Monte Carlo no certifican probabilidades reales ni rentabilidad futura.",
            "Las ampliaciones pasan pantallas actuales y límites. El commit y el optimizador operativo deben verificarlas antes de una orden."])
    write(args.output/"protocol.json",protocol)
    write(args.output/"alternatives.json",dict(alternatives=alternatives,checks=checks))
    scenarios=[]
    for drift in protocol["annual_drift_scenarios"]:
        started=time.perf_counter()
        paths=market_paths(risk["covariance"],draws=args.draws,annual_drift=drift,
                           protected_assets=(len(symbols)-1,))
        results=evaluate_alternatives(paths,alternatives=alternatives,prices=prices,initial_net_nav=nav,
                                      benchmark_index=len(symbols)-1,existing_reserve_eur=reserve)
        scenario=dict(annual_base_drift=drift,results=results,seconds=time.perf_counter()-started)
        scenarios.append(scenario)
        write(args.output/f"scenario-{int(drift*100)}.json",scenario)
        print(json.dumps(dict(drift=drift,draws=args.draws,alternatives=len(results),hold=results[0])),flush=True)
        del paths
    write(args.output/"result.json",dict(status="CONDITIONAL_CURRENT_DECISION_MONTE_CARLO",
        protocol=protocol,scenarios=scenarios,risk={k:np.asarray(v).tolist() if isinstance(v,np.ndarray) else v for k,v in risk.items()}))
    print("Evidence:",args.output,flush=True)


if __name__=="__main__":
    main()
