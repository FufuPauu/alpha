"""Event-driven whole-share manager replay with an isolated FIFO/tax/cash book.

Research adjusted closes and execution closes are separate inputs. Missing
as-traded/corporate-action provenance prevents certification of a full replay.
There are no database writes and no calls to a broker or a market provider.
"""
from bisect import bisect_right
from collections import Counter,defaultdict
from copy import deepcopy
from dataclasses import replace
from datetime import date,datetime,time,timedelta,timezone
from decimal import Decimal

import numpy as np

from .allocation import Candidate,ENTRY_LIMIT,INDIVIDUAL_LIMIT,MAX_EQUITY_WEIGHT,SECTOR_LIMIT,optimize,score
from .adaptive_risk import VOLATILITY_REDUCTION_COOLDOWN, exposure_control, volatility_sale_check
from .batch import solve_purchases
from .capital import trade_amount,recovery_preview
from .ledger import fifo_allocation,tax_scenario,TAX_TIMEZONE,MIN_PURCHASE_CENTS
from .liquidity import MIN_DAILY_TURNOVER_EUR
from .manager import PROFIT_REVIEW_UPSIDE,verified_exit
from .opportunities import purchase_opportunity
from .policy import REGION_LIMITS,STYLE_LIMITS,entry_price_ceiling,entry_price_proof,region_of
from .shadow import common_return_scenarios
from .rotation import cash_comparison,sale_projection,rotation_proposal
from .settlement import holding_period_reason
from .event_risk import earnings_block
from .factors import common_market_betas
from .frictions import bootstrap_tail,historical_fill


REPLAY_VERSION="event-manager-replay-1"


def _days(values):
    return {date.fromisoformat(k) if isinstance(k,str) else k:float(v) for k,v in values.items()
            if v is not None and np.isfinite(v) and v>0}


def replay_manager(snapshots,market, *, initial_cents=2_500_000,benchmark=None,
                   start=None,end=None,rebalance_every=5,universe_verified=False,max_sessions=4500,
                   forecast_provider=None, broker_tariff=None,review_dates=None,trade_discipline=True):
    if initial_cents <= 0 or not 1<=rebalance_every<=63 or not 1<=max_sessions<=6000:
        raise ValueError("Configuración de simulación fuera de dominio.")
    execution={s:_days(p.get("execution_prices",{})) for s,p in market.items()}
    research={s:_days(p.get("research_prices",{})) for s,p in market.items()}
    dates=sorted(set().union(*(set(p) for p in execution.values()))) if execution else []
    requested_dates=[d for d in dates if (start is None or d>=date.fromisoformat(str(start)))
           and (end is None or d<=date.fromisoformat(str(end)))]
    truncated=len(requested_dates)>max_sessions
    dates=requested_dates[:max_sessions]
    reviews={date.fromisoformat(str(day)) for day in review_dates} if review_dates is not None else None
    ordered=sorted([s for s in snapshots if (s.get("selection_evidence") or {}).get("available_at")],
        key=lambda s:(datetime.fromisoformat(s["selection_evidence"]["available_at"]),s["symbol"],str(s["id"])))
    cash,reserve=initial_cents,0
    lots,profits,received,rights=defaultdict(list),defaultdict(int),set(),{}
    capital_due=defaultdict(int)
    latest,last_trade,last_purchase={}, {}, {}
    last_volatility_sale = {}
    events,decisions,curve=[],[],[]
    pending={}
    cursor=0
    peak=float(initial_cents)
    last_nav=float(initial_cents)
    blocked=Counter()
    decision_audit=Counter()
    uncertain=set()
    inactive=set()
    forecast_driven_decisions=0
    forecast_usage=Counter()
    benchmark=_days(benchmark or {})
    benchmark_dates={str(d):p for d,p in benchmark.items()}
    actions=defaultdict(list)
    for symbol,packet in market.items():
        for event in packet.get("actions",[]):
            day=date.fromisoformat(event["effective_at"][:10])
            actions[day].append((symbol,event))
    certified=bool(universe_verified and market and all(
        p.get("execution_basis")=="AS_TRADED" and p.get("corporate_actions_complete") for p in market.values()))

    def units(symbol):
        return sum(l["units"] for l in lots[symbol])

    def mark(symbol,day):
        history=execution.get(symbol,{})
        observed=sorted(d for d in history if d<=day)
        return history[observed[-1]] if observed and (day-observed[-1]).days<=7 else None

    def quotation_price(symbol,day,eur):
        snapshot=latest.get(symbol) or {}
        currency=(snapshot.get("quote") or {}).get("currency")
        if currency=="EUR":
            return eur
        fx=(market.get(symbol,{}).get("execution_fx") or {}).get(str(day))
        return eur/float(fx) if fx and np.isfinite(fx) and fx>0 else None

    def exposure(day):
        symbols,regions,styles,sectors=Counter(),Counter(),Counter(),Counter()
        for symbol,owned in lots.items():
            if not owned:
                continue
            price=mark(symbol,day)
            if price is None or symbol in uncertain:
                return None
            value=int(round(price*units(symbol)*100))
            symbols[symbol]=value
            regions[owned[0]["region"]]+=value
            styles[owned[0]["style"]]+=value
            sector=((latest.get(symbol) or {}).get("sector") or "").casefold()
            if sector:
                sectors[sector]+=value
        receivable=sum(r["amount_cents"] for r in rights.values())
        nav=cash-reserve+sum(symbols.values())+receivable
        return dict(capital=nav,total=sum(symbols.values()),symbols=symbols,regions=regions,styles=styles,sectors=sectors)

    def execution_fill(symbol, day, price, quantity, *, is_buy):
        if broker_tariff is None:
            fill,gross,fee=trade_amount(Decimal(str(price)),quantity,is_buy=is_buy)
            return fill,gross,fee,None
        packet=market[symbol]
        observation=(packet.get("execution_friction") or {}).get(str(day),{})
        fx = packet.get("quotation_currency")
        if not observation.get("source") or fx is None:
            return None,None,None,None
        try:
            fill = historical_fill(price, quantity, 1 if is_buy else -1, adv20=observation["adv20"],
                spread=observation["spread_fraction"], daily_volatility=observation["daily_volatility"],
                tariff=broker_tariff, fx_conversion=fx!="EUR")
        except KeyError:
            fill = None
        return (fill["fill_eur"],fill["gross_cents"],fill["fee_cents"],fill) if fill else (None,None,None,None)

    def sell(symbol,quantity,price,clock,reason):
        nonlocal cash,reserve
        fill,gross,fee,costs=execution_fill(symbol,clock.date(),price,quantity,is_buy=False)
        if gross is None or gross<=fee:
            if broker_tariff is not None:
                blocked["SELL_FRICTION_INPUT_OR_LIQUIDITY"]+=1
            return
        allocated=fifo_allocation(lots[symbol],quantity)
        basis=sum(cost for _,_,cost in allocated)
        proceeds=gross-fee
        year=clock.astimezone(TAX_TIMEZONE).year
        before=tax_scenario(profits)
        profits[year]+=max(0,proceeds-basis)
        tax=tax_scenario(profits)-before
        reserve+=tax
        cash+=proceeds
        for lot,used,cost in allocated:
            lot["units"]-=used;lot["cost_cents"]-=cost
        lots[symbol]=[l for l in lots[symbol] if l["units"]]
        capital_due[symbol]=max(0,capital_due[symbol]-(proceeds-tax))
        last_trade[symbol]=dict(kind="SELL",at=clock)
        if reason == "VOLATILITY_TARGET_REDUCTION":
            last_volatility_sale[symbol] = clock.date()
        events.append(dict(at=clock.isoformat(),symbol=symbol,kind="SELL",quantity=quantity,
            proceeds_cents=proceeds,cost_basis_cents=basis,realized_pnl_cents=proceeds-basis,
            incremental_reserve_cents=tax,fees_cents=fee,fill_eur=str(fill),reason=reason,frictions=costs))
        return events[-1]

    def buy(symbol,intent,price,clock,day):
        nonlocal cash
        snapshot=latest.get(symbol)
        if (not snapshot or snapshot["id"]!=intent["analysis_id"]
                or not snapshot["selection_evidence"].get("eligible")):
            return "ANALYSIS_CHANGED_AT_FILL"
        if not units(symbol) and earnings_block(snapshot,clock):
            return "EARNINGS_BLACKOUT"
        veto=snapshot.get("filing_veto") or {}
        if veto.get("findings") and datetime.fromisoformat(veto["observed_at"])<=clock:
            return "DOCUMENT_RISK_VETO"
        if abs(price/float(intent["decision_price"])-1)>.03:
            return "PRICE_CHANGED_AT_FILL"
        quoted=quotation_price(symbol,day,price)
        if quoted is None:
            return "QUOTATION_FX_AT_FILL_MISSING"
        signal=score(snapshot,quoted)
        if signal is None:
            return "FILL_SIGNAL_MISSING"
        opportunity=purchase_opportunity(snapshot,signal,held=bool(units(symbol)),eligible=True,
            funded=bool(units(symbol) and capital_due[symbol]<=0),last_trade=last_trade.get(symbol),
            last_purchase_unit_eur=last_purchase.get(symbol),unit_eur=price)
        if not opportunity["allowed"]:
            return "OPPORTUNITY_CHANGED_AT_FILL"
        quantity=intent["quantity"]
        _,gross,fee,costs=execution_fill(symbol,day,price,quantity,is_buy=True)
        if gross is None:
            return "BUY_FRICTION_INPUT_OR_LIQUIDITY"
        cost=gross+fee
        if trade_discipline:
            ceiling = entry_price_ceiling(snapshot,snapshot["selection_evidence"])
            proof = entry_price_proof(ceiling,dict(unit_eur=price,quote=dict(price=quoted)),
                                      total_cents=cost,units=quantity)
            if not proof["allowed"]:
                return proof["reason"]
        state=exposure(day)
        if state is None or gross<MIN_PURCHASE_CENTS:
            return "CASH_OR_MINIMUM_AT_FILL"
        if intent.get("economic_plan"):
            from .capital_decision import assess_order
            economic_plan=intent["economic_plan"]|dict(mark=dict(unit_eur=str(price)))
            economic_plan["forecast"]=forecast_provider(snapshot,clock)
            proof=assess_order(economic_plan,quantity,state,clock=clock,research_only=True)
            if not proof["allowed"] or proof["status"]=="NO_APPROVED_EXPECTATION":
                return "MARGINAL_CAPITAL_NOT_JUSTIFIED"
        friction=cost-int(round(price*quantity*100))
        after_nav=state["capital"]-friction
        if cash-reserve-cost<(1-MAX_EQUITY_WEIGHT)*after_nav:
            return "CASH_OR_MINIMUM_AT_FILL"
        liquidity=(snapshot.get("metrics") or {}).get("daily_turnover_eur") or 0
        spent=sum(e.get("amount_cents",0) for e in events if e["kind"]=="BUY" and e["symbol"]==symbol and e["at"][:10]==str(day))
        if liquidity<MIN_DAILY_TURNOVER_EUR or spent+cost>.01*liquidity*100:
            return "VOLUME_AT_FILL"
        if opportunity["max_additional_weight"] is not None and cost>after_nav*opportunity["max_additional_weight"]:
            return "DIP_TRANCHE_AT_FILL"
        region,style=intent["region"],intent["style"]
        sector=(snapshot.get("sector") or "").casefold()
        if (state["symbols"][symbol]+cost>after_nav*(INDIVIDUAL_LIMIT if units(symbol) else ENTRY_LIMIT)
                or state["regions"][region]+cost>after_nav*REGION_LIMITS[region]
                or state["styles"][style]+cost>after_nav*STYLE_LIMITS[style]
                or (sector and state["sectors"][sector]+cost>after_nav*SECTOR_LIMIT)
                or state["total"]+cost>after_nav*MAX_EQUITY_WEIGHT):
            return "CONCENTRATION_AT_FILL"
        cash-=cost;capital_due[symbol]+=cost
        lots[symbol].append(dict(id=f"replay:{len(events)}",units=quantity,cost_cents=cost,region=region,style=style,
                                 opened_at=clock))
        last_trade[symbol]=dict(kind="BUY",at=clock)
        last_purchase[symbol]=cost/100/quantity
        events.append(dict(at=clock.isoformat(),symbol=symbol,kind="BUY",quantity=quantity,
            amount_cents=cost,fees_cents=fee,analysis_id=snapshot["id"],reason=intent["reason"],frictions=costs))
        return None

    for index,day in enumerate(dates):
        clock=datetime.combine(day,time.max,tzinfo=timezone.utc)
        if broker_tariff is not None and cash < 0 and index:
            charge=round(-cash*broker_tariff.financing_apr*(day-dates[index-1]).days/365)
            cash-=charge
            events.append(dict(at=clock.isoformat(),kind="FINANCING",amount_cents=charge))
        # Corporate actions precede orders and use units entitled before today's fills.
        for symbol,event in actions.get(day,[]):
            identity=event["id"]
            if identity in received:
                continue
            received.add(identity)
            if event["kind"]=="SPLIT":
                ratio=Decimal(str(event["numerator"]))/Decimal(str(event["denominator"]))
                if any(Decimal(l["units"])*ratio != (Decimal(l["units"])*ratio).to_integral_value() for l in lots[symbol]):
                    uncertain.add(symbol);blocked["FRACTIONAL_CORPORATE_ACTION"]+=1
                    continue
                for lot in lots[symbol]:
                    lot["units"]=int(Decimal(lot["units"])*ratio)
                if symbol in last_purchase:
                    last_purchase[symbol]/=float(ratio)
            elif event["kind"]=="DIVIDEND" and units(symbol):
                amount=int(round(units(symbol)*float(event["amount_eur"])*100))
                rights[identity]=dict(amount_cents=amount,payment_at=event.get("payment_at"),symbol=symbol)
                year=clock.astimezone(TAX_TIMEZONE).year
                before=tax_scenario(profits);profits[year]+=amount;reserve+=tax_scenario(profits)-before
            elif event["kind"]=="DELISTING":
                inactive.add(symbol)
                pending.pop(symbol,None)
                settlement=event.get("cash_per_share_eur")
                if settlement is None:
                    uncertain.add(symbol);blocked["DELISTING_SETTLEMENT_UNKNOWN"]+=1;continue
                if not np.isfinite(settlement) or settlement<0:
                    raise ValueError("Liquidación de exclusión inválida.")
                owned=units(symbol)
                basis=sum(l["cost_cents"] for l in lots[symbol])
                amount=int(round(owned*settlement*100))
                cash+=amount
                year=clock.astimezone(TAX_TIMEZONE).year
                before=tax_scenario(profits);profits[year]+=max(0,amount-basis);reserve+=tax_scenario(profits)-before
                lots[symbol]=[]
                events.append(dict(at=clock.isoformat(),symbol=symbol,kind="DELISTING_SETTLEMENT",quantity=owned,
                    amount_cents=amount,cost_basis_cents=basis,realized_pnl_cents=amount-basis))
        for identity,right in list(rights.items()):
            if right["payment_at"] and right["payment_at"][:10]<=str(day):
                cash+=right["amount_cents"]
                events.append(dict(at=clock.isoformat(),kind="DIVIDEND_PAYMENT",symbol=right["symbol"],amount_cents=right["amount_cents"]))
                del rights[identity]
        # Only information available by this session is visible to execution/research.
        while cursor<len(ordered) and datetime.fromisoformat(ordered[cursor]["selection_evidence"]["available_at"])<=clock:
            snapshot=ordered[cursor];latest[snapshot["symbol"]]=snapshot;cursor+=1
        for symbol,intent in list(pending.items()):
            if day<=intent["decision_day"] or symbol not in execution or day not in execution[symbol]:
                continue
            if intent["action"]=="ROTATE":
                buyer=intent["buyer"]["symbol"]
                if day not in execution.get(buyer,{}):
                    if (day-intent["decision_day"]).days>7:
                        del pending[symbol];blocked["ROTATION_NO_COMMON_EXECUTION_SESSION"]+=1
                    continue
            del pending[symbol]
            price=execution[symbol][day]
            snapshot=latest.get(symbol)
            if symbol in uncertain:
                blocked["CORPORATE_ACTION_UNRECONCILED"]+=1;continue
            if intent["action"]=="SELL":
                quantity=min(intent["quantity"],units(symbol))
                reason=intent["reason"]
                if trade_discipline:
                    problem=holding_period_reason(lots[symbol],quantity,[reason],clock,intent.get("analysis_as_of"))
                    if problem:
                        blocked[problem]+=1
                        continue
                if reason=="LOW_REMAINING_UPSIDE":
                    quoted=quotation_price(symbol,day,price)
                    signal=score(snapshot,quoted) if snapshot and quoted else None
                    preview=sale_projection(lots[symbol],Decimal(str(price)),quantity,dict(profits),clock)
                    if not signal or not cash_comparison(preview,signal["upside"])["positive_cash_advantage"]:
                        blocked["SALE_TO_CASH_NOT_JUSTIFIED"]+=1
                        continue
                if trade_discipline and intent["reason"]=="VOLATILITY_TARGET_REDUCTION":
                    risk_assets,returns=intent["risk_context"]
                    state=exposure(day)
                    if not state or not set(state["symbols"]).issubset(risk_assets) or not units(symbol):
                        blocked["VOLATILITY_COMPARISON_UNAVAILABLE"]+=1
                        continue
                    weights=[state["symbols"][name]/state["capital"] for name in risk_assets]
                    proof=volatility_sale_check(returns,weights,risk_assets.index(symbol),quantity*price*100/state["capital"])
                    if not proof["allowed"]:
                        blocked[proof["reason"]]+=1
                        continue
                sell(symbol,quantity,price,clock,reason)
                continue
            if intent["action"]=="ROTATE":
                buyer=intent["buyer"]["symbol"]
                buyer_snapshot=latest.get(buyer)
                if (not snapshot or snapshot["id"]!=intent["analysis_id"] or not buyer_snapshot
                        or buyer_snapshot["id"]!=intent["buyer"]["analysis_id"] or units(symbol)<intent["quantity"]):
                    blocked["ROTATION_THESIS_CHANGED_AT_FILL"]+=1;continue
                seller_plan=deepcopy(intent["seller_plan"]);buyer_plan=deepcopy(intent["buyer_plan"])
                if trade_discipline and (problem:=holding_period_reason(lots[symbol],intent["quantity"],
                        ["AFTER_TAX_ROTATION_ADVANTAGE"],clock)):
                    blocked[problem]+=1
                    continue
                seller_quote=quotation_price(symbol,day,price)
                buyer_price=execution[buyer][day]
                buyer_quote=quotation_price(buyer,day,buyer_price)
                if seller_quote is None or buyer_quote is None:
                    blocked["ROTATION_QUOTATION_FX_MISSING"]+=1;continue
                seller_plan["mark"]=dict(unit_eur=str(price),quote=dict(price=str(seller_quote)))
                buyer_plan["mark"]=dict(unit_eur=str(buyer_price),quote=dict(price=str(buyer_quote)))
                preview=sale_projection(lots[symbol],Decimal(str(price)),intent["quantity"],dict(profits),clock)
                proof=rotation_proposal(snapshot,seller_plan,preview,buyer_snapshot,buyer_plan,
                    (buyer_snapshot.get("metrics") or {}).get("daily_turnover_eur",0)*.01*100)
                if not proof or proof["buyer_units_required"]!=intent["buyer"]["quantity"]:
                    blocked["ROTATION_ADVANTAGE_CHANGED_AT_FILL"]+=1;continue
                saved=deepcopy((cash,reserve,lots,profits,capital_due,last_trade,last_purchase,events))
                movement=sell(symbol,intent["quantity"],price,clock,"AFTER_TAX_ROTATION_ADVANTAGE")
                reason=buy(buyer,intent["buyer"],buyer_price,clock,day) if movement else "SALE_BELOW_FEES"
                if reason:
                    cash,reserve,lots,profits,capital_due,last_trade,last_purchase,events=saved
                    blocked["ROTATION_ATOMIC_ROLLBACK"]+=1
                continue
            reason=buy(symbol,intent,price,clock,day)
            if reason:
                blocked[reason]+=1
        state=exposure(day)
        if state is None:
            blocked["INCOMPLETE_MARKS"]+=1;continue
        nav=state["capital"];peak=max(peak,nav)
        curve.append(dict(date=str(day),net_nav_cents=nav,cash_cents=cash,reserve_cents=reserve,
            receivables_cents=sum(r["amount_cents"] for r in rights.values()),equity_cents=state["total"],
            drawdown=nav/peak-1,benchmark=benchmark.get(day)))
        last_nav=nav
        scheduled=day in reviews if reviews is not None else index%rebalance_every==0
        if not scheduled or nav<=0:
            continue
        decision_audit["SCHEDULED_REVIEWS"]+=1
        candidates,plans,series=[],{},{}
        for symbol,snapshot in latest.items():
            if symbol in inactive:
                continue
            price=mark(symbol,day)
            frozen=snapshot["selection_evidence"]
            decision_audit["SNAPSHOTS_REVIEWED"]+=1
            if frozen.get("eligible"):
                decision_audit["ELIGIBLE_SNAPSHOTS_REVIEWED"]+=1
            held=units(symbol)
            if not price or symbol not in market:
                continue
            if held and state["symbols"][symbol]/nav>INDIVIDUAL_LIMIT:
                quantity=held-int(nav*(INDIVIDUAL_LIMIT-.0005)/100/price)
                pending[symbol]=dict(action="SELL",quantity=quantity,decision_day=day,reason="POSITION_CONCENTRATION_BREACH")
                continue
            quoted=quotation_price(symbol,day,price)
            if quoted is None:
                blocked["QUOTATION_FX_MISSING"]+=1;continue
            signal=score(snapshot,quoted)
            if signal is None:
                decision_audit["SIGNAL_UNAVAILABLE"]+=1
                continue
            close=verified_exit(snapshot,signal) if held else None
            if close:
                proof = holding_period_reason(lots[symbol],held,[close],clock,snapshot["as_of"]) if trade_discipline else None
                if not proof:
                    pending[symbol]=dict(action="SELL",quantity=held,decision_day=day,reason=close,analysis_as_of=snapshot["as_of"])
                    continue
                blocked[proof]+=1
            fresh=timedelta(0)<=clock-datetime.fromisoformat(frozen["available_at"])<=timedelta(hours=24)
            fresh=fresh and abs(quoted/float(snapshot["quote"]["price"])-1)<=.03
            prior_fx=(snapshot.get("fx") or {}).get("eur_per_unit")
            current_fx=price/quoted
            if prior_fx and abs(current_fx/float(prior_fx)-1)>.03:
                fresh=False
            if held and fresh and frozen.get("eligible") and capital_due[symbol]>0:
                recovery=recovery_preview(lots[symbol],Decimal(str(price)),dict(state="AT_RISK",units=held,
                    unrecovered_cents=capital_due[symbol]),dict(profits),clock)
                if recovery and (not trade_discipline or not holding_period_reason(
                        lots[symbol],recovery["units_sold"],["RECOVER_DEPLOYED_CAPITAL"],clock)):
                    pending[symbol]=dict(action="SELL",quantity=recovery["units_sold"],decision_day=day,reason="RECOVER_DEPLOYED_CAPITAL")
                    continue
            observed={d:p for d,p in research.get(symbol,{}).items() if d<day}
            if len(observed)<81:
                if held:
                    blocked["HELD_RISK_MISSING"]+=1
                continue
            region=lots[symbol][0]["region"] if held else region_of(snapshot.get("country"))
            strategy=frozen.get("strategy") or "VALUE"
            style=lots[symbol][0]["style"] if held else "LARGE" if strategy=="LARGE_DIP" else strategy
            if not region or style not in STYLE_LIMITS:
                continue
            weight=state["symbols"][symbol]/nav
            allowed=purchase_opportunity(snapshot,signal,held=bool(held),eligible=bool(frozen.get("eligible") and fresh),
                funded=held and capital_due[symbol]<=0,last_trade=last_trade.get(symbol),
                last_purchase_unit_eur=last_purchase.get(symbol),unit_eur=price)
            veto = snapshot.get("filing_veto") or {}
            if ((not held and earnings_block(snapshot,clock))
                    or (veto.get("findings") and datetime.fromisoformat(veto["observed_at"])<=clock)):
                allowed["allowed"] = False
            if not held and not allowed["allowed"]:
                decision_audit["ENTRY_REJECTED_BY_OPPORTUNITY"]+=1
                if frozen.get("eligible") and not fresh:
                    decision_audit["ELIGIBLE_ENTRY_STALE_OR_PRICE_CHANGED"]+=1
                continue
            limit=INDIVIDUAL_LIMIT if held else ENTRY_LIMIT
            if not allowed["allowed"]:
                limit=min(limit,weight)
            elif allowed["max_additional_weight"] is not None:
                limit=min(limit,weight+allowed["max_additional_weight"])
            if trade_discipline and held and signal["upside"]<PROFIT_REVIEW_UPSIDE:
                limit=min(limit,weight*.55)
            sector=(snapshot.get("sector") or "").casefold()
            candidate=Candidate(symbol,region,style,weight,limit,signal["score"],fixed=not fresh and bool(held),sector=sector)
            candidates.append(candidate);series[symbol]=observed
            decision_audit["ALLOCATION_CANDIDATES"]+=1
            liquidity=(snapshot.get("metrics") or {}).get("daily_turnover_eur") or 0
            plans[symbol]=dict(symbol=symbol,analysis_id=snapshot["id"],current_units=held,current_weight=weight,
                target_units=held,allocation_limit=limit,region=region,style=style,sector=sector,metrics=signal,reasons=[],capital_cents=nav,
                mark=dict(unit_eur=str(price),quote=dict(price=str(quoted))),liquidity_budget_cents=int(.01*liquidity*100) if liquidity>=MIN_DAILY_TURNOVER_EUR else 0,
                opportunity=allowed,action="HOLD" if held else "WAIT")
            if trade_discipline:
                plans[symbol]["entry_price_ceiling"] = entry_price_ceiling(snapshot,frozen)
        represented={a.symbol for a in candidates}
        if any(units(s) and s not in represented for s in lots):
            blocked["INCOMPLETE_PORTFOLIO_RISK"]+=1;continue
        if not candidates:
            continue
        # The same interval alignment and risk optimizer as the live manager.
        intervals,returns=common_return_scenarios(candidates,series)
        if len(intervals)<80:
            blocked["COMMON_HISTORY_MISSING"]+=1;continue
        betas=common_market_betas(returns,intervals,benchmark_dates)
        if betas is not None:
            candidates=[replace(a,beta=float(b)) for a,b in zip(candidates,betas)]
        result=optimize(candidates,returns,block_new=nav/peak-1<=-.08)
        if not result:
            decision_audit["OPTIMIZER_WITHOUT_SOLUTION"]+=1
            continue
        decision_audit["OPTIMIZER_SOLUTIONS"]+=1
        decision_audit["POSITIVE_TARGET_WEIGHTS"]+=sum(w>0 for w in result["weights"].values())
        if forecast_provider:
            from .planning import plan_sequence
            forecasts={a.symbol:forecast_provider(latest[a.symbol],clock) for a in candidates}
            from .capital_decision import attach_capital_risk
            attach_capital_risk(plans,candidates,returns,diagnostic=result["adaptive_risk"])
            for symbol,forecast in forecasts.items():
                plans[symbol].update(forecast=forecast,research_only=True,
                    daily_turnover_eur=(latest[symbol].get("metrics") or {}).get("daily_turnover_eur"))
            caps=[(latest[a.symbol].get("metrics") or {}).get("market_cap_eur") for a in candidates]
            economic=plan_sequence(candidates,returns,forecasts,turnover_budget=result["turnover_limit"],
                blocked=nav/peak-1<=-.08,research_only=True,market_caps=caps if all(v and v>0 for v in caps) else None)
            if economic["status"]=="PLANNED":
                result["weights"]=economic["weights"]
                forecast_driven_decisions+=1
                term_structure = set(economic["term_structure_symbols"])
                used = {f"{forecast['cohort']}|{horizon}"
                        for symbol, forecast in forecasts.items() if forecast.get("cohort")
                        for horizon in (("21", "63") if symbol in term_structure else ("21",))
                        if horizon in forecast.get("horizons", {})}
                forecast_usage.update(used)
        optional_sellers=[]
        target_weights,controls=exposure_control(returns,[a.weight for a in candidates],
            [result["weights"][a.symbol] for a in candidates],peak_drawdown=nav/peak-1)
        result["weights"]={a.symbol:float(w if not a.fixed else a.weight) for a,w in zip(candidates,target_weights)}
        risk_reduction=controls["breaker_active"] or controls["target_exposure_scale"]<1
        volatility_buy_guard = trade_discipline and controls["recent_current_volatility"] > controls["target_annual_volatility"]
        risk_reduction |= volatility_buy_guard
        for asset_index,candidate in enumerate(candidates):
            plan=plans[candidate.symbol];target=result["weights"][candidate.symbol]
            price=float(plan["mark"]["unit_eur"])
            if target>candidate.weight+1e-10 and plan["opportunity"]["allowed"] and not volatility_buy_guard:
                if risk_reduction:
                    plan["allocation_limit"]=min(plan["allocation_limit"],target)
                plan.update(desired_weight=target,purchase_allowed=True)
            elif units(candidate.symbol) and target<candidate.weight-(0 if risk_reduction else .015) and not candidate.fixed:
                quantity=units(candidate.symbol)-max(0 if risk_reduction else 1,int(target*nav/100/price))
                if quantity>0:
                    if risk_reduction:
                        reason = "CIRCUIT_BREAKER_REDUCTION" if trade_discipline and controls["breaker_active"] else "RISK_TARGET_REDUCTION"
                        if trade_discipline and not controls["breaker_active"]:
                            reason = "VOLATILITY_TARGET_REDUCTION"
                            cutoff = intervals[-VOLATILITY_REDUCTION_COOLDOWN][1]
                            last = last_volatility_sale.get(candidate.symbol)
                            proof = volatility_sale_check(returns,[a.weight for a in candidates],asset_index,
                                quantity*price*100/nav,cooling_down=last is not None and last>=cutoff)
                            if not proof["allowed"]:
                                blocked[proof["reason"]]+=1
                                continue
                        pending[candidate.symbol]=dict(action="SELL",quantity=quantity,decision_day=day,reason=reason)
                        if reason == "VOLATILITY_TARGET_REDUCTION":
                            pending[candidate.symbol]["risk_context"] = ([a.symbol for a in candidates],returns)
                    else:
                        optional_sellers.append((plan,quantity))
        batch=solve_purchases(list(plans.values()),state,cash-reserve,int(nav*result["turnover_limit"]),clock=clock)
        for symbol,order in batch["orders"].items():
            plan=plans[symbol]
            pending[symbol]=dict(action="BUY",quantity=order["units"],decision_day=day,analysis_id=plan["analysis_id"],
                decision_price=plan["mark"]["unit_eur"],region=plan["region"],style=plan["style"],
                economic_plan=plan if plan.get("capital_decision",{}).get("model_id") else None,
                reason=plan["opportunity"]["mode"])
        # Voluntary rotations need a net model advantage and linked next-session
        # fills. Sale and replacement are rolled back together if either fails.
        for seller,quantity in optional_sellers:
            symbol=seller["symbol"]
            if trade_discipline and (problem:=holding_period_reason(lots[symbol],quantity,
                    ["RISK_OR_TARGET_WEIGHT_REDUCTION"],clock)):
                blocked[problem]+=1
                continue
            seller["target_units"]=seller["current_units"]-quantity
            preview=sale_projection(lots[symbol],Decimal(seller["mark"]["unit_eur"]),quantity,dict(profits),clock)
            if trade_discipline and seller["metrics"]["upside"]<PROFIT_REVIEW_UPSIDE and cash_comparison(
                    preview,seller["metrics"]["upside"])["positive_cash_advantage"]:
                pending[symbol]=dict(action="SELL",quantity=quantity,decision_day=day,reason="LOW_REMAINING_UPSIDE")
                continue
            for buyer in sorted(plans.values(),key=lambda p:-p["metrics"]["score"]):
                if buyer["symbol"]==symbol or not buyer.get("purchase_allowed"):
                    continue
                proof=rotation_proposal(latest[symbol],seller,preview,latest[buyer["symbol"]],buyer,buyer["liquidity_budget_cents"])
                if not proof:
                    continue
                purchase=dict(symbol=buyer["symbol"],analysis_id=buyer["analysis_id"],quantity=proof["buyer_units_required"],
                    decision_price=buyer["mark"]["unit_eur"],region=buyer["region"],style=buyer["style"],reason="AFTER_TAX_ROTATION_ADVANTAGE")
                turnover=(preview["market_cents"]+int(float(purchase["decision_price"])*purchase["quantity"]*100))/nav
                turnover+=sum(p["quantity"]*float(p.get("decision_price",mark(s,day) or 0))*100/nav
                    for s,p in pending.items() if s not in {symbol,buyer["symbol"]} and p["action"] in {"BUY","SELL"})
                if turnover>result["turnover_limit"]+1e-8:
                    continue
                pending.pop(buyer["symbol"],None)
                pending[symbol]=dict(action="ROTATE",analysis_id=seller["analysis_id"],quantity=quantity,
                    decision_day=day,buyer=purchase,seller_plan=deepcopy(seller),buyer_plan=deepcopy(buyer))
                break
            if any(p["action"]=="ROTATE" for p in pending.values()):
                break
        decisions.append(dict(at=clock.isoformat(),weights=result["weights"],orders=len(batch["orders"]),
            information_ids={s:p["analysis_id"] for s,p in plans.items()},
            candidate_betas={asset.symbol:asset.beta for asset in candidates}))
    certified=certified and not uncertain and not blocked["INCOMPLETE_MARKS"] and not truncated
    if broker_tariff is not None:
        certified &= not (blocked["SELL_FRICTION_INPUT_OR_LIQUIDITY"] or blocked["BUY_FRICTION_INPUT_OR_LIQUIDITY"])
    equity=np.asarray([r["net_nav_cents"] for r in curve], dtype=float)
    tail=bootstrap_tail(equity[1:]/equity[:-1]-1) if len(equity)>1 and (equity>0).all() else None
    final_marks_complete=bool(curve and dates and curve[-1]["date"]==str(dates[-1]) and not uncertain)
    ending_positions=[]
    for symbol,owned in sorted(lots.items()):
        if not owned:
            continue
        basis=sum(lot["cost_cents"] for lot in owned)
        price=mark(symbol,dates[-1]) if final_marks_complete else None
        market_cents=round(price*units(symbol)*100) if price is not None else None
        ending_positions.append(dict(symbol=symbol,units=units(symbol),cost_basis_cents=basis,
            market_value_cents=market_cents,
            unrealized_capital_gain_cents=market_cents-basis if market_cents is not None else None))
    return dict(version=REPLAY_VERSION,status="COMPLETE_VERIFIED_INPUTS" if certified and curve else
        "DESCRIPTIVE_UNVERIFIED_INPUTS" if curve else "NO_REPLAYABLE_SESSIONS",curve=curve,events=events,
        decisions=decisions,decision_audit=dict(decision_audit),initial_cents=initial_cents,final_net_nav_cents=int(last_nav),
        total_return=last_nav/initial_cents-1,blocked=dict(blocked),orders_pending=len(pending),
        forecast_driven_decisions=forecast_driven_decisions,forecast_usage=dict(forecast_usage),
        review_schedule_basis="EXPLICIT_DATES" if reviews is not None else "SESSION_OFFSET",
        sessions_requested=len(requested_dates),sessions_replayed=len(dates),truncated=truncated,
        universe_verified=universe_verified,execution_inputs_verified=certified,
        ending_positions=ending_positions,final_marks_complete=final_marks_complete,
        trade_discipline=trade_discipline,
        uncertain_symbols=sorted(uncertain),net_return_tail=tail,
        broker_tariff=broker_tariff.source if broker_tariff is not None else None,
        assumptions=["Decisión tras el cierre; ejecución en el siguiente cierre observado, sin anticipar su precio.",
            "Mismo FIFO, costes de referencia, reserva fiscal, recuperación de capital, tickets y optimizador del gestor.",
            "Aproximación diaria; no reproduce sesiones intradía ni acredita calidad de ejecución.",
            "Las sustituciones voluntarias usan el mismo margen económico FIFO/fiscal y deshacen la venta si falla la compra asociada.",
            "Sin universo histórico y precios as-traded certificados, esta reproducción no autoriza modelos."])
