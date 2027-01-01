from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal

from finding_alphas.db import Jsonb, now
from .allocation import ENTRY_LIMIT, INDIVIDUAL_LIMIT, MAX_EQUITY_WEIGHT, TOTAL_TURNOVER, SECTOR_LIMIT, sleeve_limit
from .capital import recovery_order, trade_amount
from .ledger import (MAX_ORDER_UNITS, MIN_PURCHASE_CENTS, PaperLedger, fifo_allocation,
                     cents, issuer_already_held, sale_lots)
from .policy import DEFAULT_FILTERS, REGION_LIMITS, STYLE_LIMITS, entry_price_ceiling, entry_price_proof
from .liquidity import remaining_purchase_capacity
from .mandate import minimum_cash_cents


MAX_ORDER_AGE = 25*60
MIN_HOLD_DAYS = 30
HARD_SELL_REASONS = {"NEGATIVE_CASH_AND_DRAWDOWN", "POSITION_CONCENTRATION_BREACH",
                     "CIRCUIT_BREAKER_REDUCTION"}
THESIS_EXIT_REASONS = {"THESIS_REVERSED", "NEGATIVE_CASH_AND_DRAWDOWN"}


def holding_sale_reason(conn,plan,clock):
    quantity = plan["current_units"]-plan["target_units"]
    return holding_period_reason(sale_lots(conn,plan["symbol"]),quantity,plan["reasons"],clock,
                                 (plan.get("thesis") or {}).get("analysis_as_of"))


def holding_period_reason(lots,quantity,reasons,clock,analysis_as_of=None):
    if HARD_SELL_REASONS.intersection(reasons):
        return None
    if not 0 < quantity <= sum(lot["units"] for lot in lots):
        return "POSITION_CHANGED"
    allocations = fifo_allocation(lots,quantity)
    opened = [lot["opened_at"] for lot,_,_ in allocations if lot["opened_at"]]
    if not opened:
        return None
    newest = max(opened)
    if "THESIS_REVERSED" in reasons:
        if not analysis_as_of or datetime.fromisoformat(analysis_as_of)<=newest:
            return "THESIS_REFRESH_REQUIRED"
    elif clock-newest<timedelta(days=MIN_HOLD_DAYS):
        return "MINIMUM_HOLD_PERIOD"
    return None


def exposure_state(conn,account,clock,*,override_symbol=None,override_mark=None):
    """Read NAV and all exposures on the same transaction and current quote basis."""
    from .marks import marked_lots, nav_document
    from .actions import dividend_receivables
    lots = marked_lots(conn)
    if override_symbol:
        for lot in lots:
            if lot["symbol"]==override_symbol:
                lot["mark"] = override_mark
    nav = nav_document(account,lots,clock,receivables_cents=dividend_receivables(conn))
    if not nav["allocation_ready"]:
        return None
    regions,styles,symbols,sectors = Counter(),Counter(),Counter(),Counter()
    classification = {}
    if lots:
        reviews = conn.execute("""SELECT DISTINCT ON(symbol) symbol,snapshot->>'sector' AS sector
            FROM analysis WHERE symbol=ANY(%s) AND as_of<=%s ORDER BY symbol,as_of DESC,created_at DESC""",
            (list({lot["symbol"] for lot in lots}),clock)).fetchall()
        classification = {row["symbol"]: row["sector"].casefold() for row in reviews if row["sector"]}
    for lot,position in zip(lots,nav["positions"]):
        value = position["value_cents"]
        regions[lot["region"]]+=value
        styles[lot["style"]]+=value
        symbols[lot["symbol"]]+=value
        if sector := classification.get(lot["symbol"]):
            sectors[sector] += value
    for symbol,buffer in nav["reference_buffers"].items():
        symbols[symbol] += buffer
        lot = next(lot for lot in lots if lot["symbol"]==symbol)
        regions[lot["region"]] += buffer
        styles[lot["style"]] += buffer
        if sector := classification.get(symbol):
            sectors[sector] += buffer
    return dict(capital=nav["risk_nav_cents"],total=sum(symbols.values()),
                regions=regions,styles=styles,symbols=symbols,sectors=sectors)


def order_quote_reason(mark,clock):
    quote = mark["quote"]
    stamp = datetime.fromisoformat(quote["observed_at"])
    if quote.get("session_open") is not True:
        return "SESSION_NOT_OPEN"
    if quote.get("session_end") and datetime.fromisoformat(quote["session_end"])<=clock:
        return "SESSION_NOT_OPEN"
    if quote.get("session_start") and stamp<datetime.fromisoformat(quote["session_start"]):
        return "QUOTE_EXPIRED"
    if not -90 <= (clock-stamp).total_seconds() <= MAX_ORDER_AGE:
        return "QUOTE_EXPIRED"
    if not 0 <= (clock.date()-datetime.fromisoformat(mark["fx"]["date"]).date()).days <= 5:
        return "FX_EXPIRED"
    return None


def entry_headroom(exposure,account,capital,symbol,region,style,held,*,directed_allocation=False):
    headroom = min(int(capital*(INDIVIDUAL_LIMIT if held else ENTRY_LIMIT))-exposure["symbols"][symbol],
        int(capital*MAX_EQUITY_WEIGHT)-exposure["total"],
        int(capital*sleeve_limit(REGION_LIMITS[region]))-exposure["regions"][region],
        account["cash_cents"]-account["reserve_cents"]-minimum_cash_cents(capital))
    if directed_allocation:
        return headroom
    return min(headroom,int(capital*sleeve_limit(STYLE_LIMITS[style]))-exposure["styles"][style])


def managed_order(conn,account,key,plan,capital_mark,buy_budget=None,*,ticket_context=None,scheduled=None,
                  sale_risk_context=None,buy_risk_context=None):
    symbol,action = plan["symbol"],plan["action"]
    active = conn.execute("SELECT * FROM paper_lot").fetchall()
    matching = [lot for lot in active if lot["symbol"]==symbol]
    held = sum(lot["units"] for lot in matching)
    if held!=plan["current_units"]:
        return None,"POSITION_CHANGED"
    mark = plan.get("mark")
    if not mark:
        return None,"QUOTE_UNAVAILABLE"
    if mark["quote"].get("symbol") not in {None,symbol}:
        return None,"QUOTE_WRONG_LISTING"
    clock = now()
    if scheduled and clock>=datetime.fromisoformat(scheduled["expires_at"]):
        return None,"SESSION_WINDOW_EXPIRED"
    problem = order_quote_reason(mark,clock)
    if problem:
        return None,problem
    unit = Decimal(mark["unit_eur"])
    is_buy = action in {"BUY","OVERWEIGHT"}
    directed_units = scheduled is not None and scheduled.get("units") is not None
    directed_allocation = bool(scheduled and scheduled.get("target_position"))
    user_order = directed_units or directed_allocation
    units = plan["target_units"]-held if is_buy else held-plan["target_units"]
    if not isinstance(units,int) or not 1<=units<=MAX_ORDER_UNITS:
        return None,"WHOLE_SHARES"
    if directed_units and units!=scheduled["units"]:
        return None,"POSITION_CHANGED"
    if is_buy and not user_order and unit*units*100<MIN_PURCHASE_CENTS:
        return None,"MINIMUM_PURCHASE_EXCEEDS_LIMIT"
    fill,gross,fee = trade_amount(unit,units,is_buy=is_buy)
    details = dict(execution="USER_SCHEDULED_PAPER_BUY" if scheduled else "AUTONOMOUS_PAPER",
                   action=action,analysis_id=plan.get("analysis_id"),
                   quote=mark["quote"],fx=mark["fx"],fill_eur=str(fill),gross_cents=gross,fees_cents=fee,
                   decision_market_cents=cents(unit*units),
                   slippage_bps=10,reasons=plan["reasons"],strategy=plan.get("strategy"),thesis=plan.get("thesis"))
    details["purchase_opportunity"] = plan.get("purchase_opportunity")
    details["learning"] = (plan.get("metrics") or {}).get("learning")
    details["forecast"] = plan.get("forecast")
    details["decision_context"] = {k:plan.get(k) for k in ("current_units","target_units","current_weight","target_weight",
        "metrics","qualitative_context","execution_schedule","rotation","capital_recovery","capital_decision")}
    if not is_buy:
        if problem := holding_sale_reason(conn,plan,clock):
            return None,problem
        reasons = set(plan["reasons"])
        if reasons & THESIS_EXIT_REASONS:
            proof = thesis_exit_proof(conn,plan,clock)
            plan["thesis_at_execution"] = details["decision_context"]["thesis_at_execution"] = proof
            if not proof["allowed"]:
                return None,proof["reason"]
        if gross<=fee:
            return None,"SALE_BELOW_FEES"
        if "VOLATILITY_TARGET_REDUCTION" in plan["reasons"] and not HARD_SELL_REASONS.intersection(plan["reasons"]):
            proof = volatility_sale_proof(conn,account,plan,clock,sale_risk_context)
            plan["sale_risk"] = details["decision_context"]["sale_risk"] = proof
            if not proof["allowed"]:
                return None,proof["reason"]
        if action == "FREE_CALL":
            if (plan.get("thesis") or {}).get("status") != "VALIDATED_QUANTITATIVE":
                return None,"THESIS_REFRESH_REQUIRED"
            latest = conn.execute("SELECT id FROM analysis WHERE symbol=%s ORDER BY as_of DESC,created_at DESC LIMIT 1",
                                  (symbol,)).fetchone()
            if not latest or str(latest["id"]) != plan["analysis_id"]:
                return None,"THESIS_REFRESH_REQUIRED"
            _,recovery = recovery_order(conn,symbol,unit,clock)
            if recovery is None or recovery["units_sold"] != units or plan["target_units"] != recovery["units_remaining"]:
                return None,"CAPITAL_RECOVERY_CHANGED"
            details["capital_recovery"] = recovery
        if plan.get("rotation_target"):
            from .rotation import assess_rotation
            filters = conn.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
            proof = assess_rotation(conn,plan,[plan["rotation_target"]],clock,filters["value"] if filters else {})
            if proof["status"]!="APPROVED":
                return None,proof["reason"]
            plan["rotation"] = proof
            details["rotation"] = proof
            details["decision_context"]["rotation"] = proof
        from .rotation import sale_comparison
        comparison = sale_comparison(conn,plan,clock)
        details["decision_context"]["alternatives"] = comparison
        if plan.get("sell_to_cash") and not comparison.get("positive_cash_advantage"):
            return None,"SALE_TO_CASH_NOT_JUSTIFIED"
        if plan.get("sell_to_cash"):
            details["cash_exit"] = True
        feedback = ((plan.get("rotation") or {}).get("learning") if plan.get("rotation_target") else
                    comparison.get("learning") if plan.get("sell_to_cash") else None)
        if feedback:
            details.update(experience_lineage=feedback["lineage"],issuer_key=plan.get("issuer"))
            details["decision_context"]["sale_learning"] = feedback
        return PaperLedger.settle_sale(conn,key,symbol,units,gross-fee,details,stamp=clock),None

    issuer = plan["issuer"]
    if any(lot["issuer_key"]==issuer and lot["symbol"]!=symbol for lot in active):
        return None,"ISSUER_ALREADY_HELD"
    exposure = exposure_state(conn,account,clock,override_symbol=symbol,override_mark=mark)
    if exposure is None:
        return None,"PORTFOLIO_MARKS_INCOMPLETE"
    capital = min(exposure["capital"],capital_mark)
    cost = gross+fee
    if rounding := plan.get("ticket_rounding"):
        from .batch import purchase_size, ticket_risk
        proof = ticket_risk(symbol,purchase_size(unit,units),exposure,*ticket_context,
                            rounding["original_target_weight"]) if ticket_context else None
        if proof is None:
            return None,"TICKET_RISK_CHANGED"
        details["decision_context"]["ticket_rounding"] = proof
    if any(value>capital*INDIVIDUAL_LIMIT+1 for held_symbol,value in exposure["symbols"].items() if held_symbol!=symbol):
        return None,"PORTFOLIO_CONCENTRATION_BREACH"
    region,style = plan["region"],plan["style"]
    if region not in REGION_LIMITS or style not in STYLE_LIMITS:
        return None,"CLASSIFICATION_UNAVAILABLE"
    existing_cost = exposure["symbols"][symbol]
    allowed = entry_headroom(exposure,account,capital,symbol,region,style,held,directed_allocation=directed_allocation)
    if cost>allowed:
        return None,"CASH_OR_EXPOSURE_LIMIT"
    if buy_budget is not None and cost>buy_budget:
        return None,"BUY_TURNOVER_LIMIT"
    latest = conn.execute("SELECT id,snapshot FROM analysis WHERE symbol=%s ORDER BY as_of DESC,created_at DESC LIMIT 1",(symbol,)).fetchone()
    if not latest or str(latest["id"])!=str(plan.get("analysis_id")):
        return None,"ANALYSIS_CHANGED_OR_UNAVAILABLE"
    from .event_risk import earnings_block
    from finding_alphas.research.document_signals import document_veto
    snapshot = latest["snapshot"]
    from finding_alphas.research.math_approval import review_snapshot
    from finding_alphas.research.hub_committee import positive_ev
    if document_veto(conn, snapshot, clock):
        return None,"DOCUMENT_RISK_VETO"
    if not held and earnings_block(snapshot, clock):
        return None,"EARNINGS_BLACKOUT"
    sector = (snapshot.get("sector") or "").casefold()
    post_trade_capital = Decimal(capital)-(cost-unit*units*100)
    if sector and exposure["sectors"].get(sector,0)+cost > Decimal(str(SECTOR_LIMIT))*post_trade_capital:
        return None,"SECTOR_CONCENTRATION_LIMIT"
    gate = conn.execute("SELECT value FROM app_config WHERE key='intraday_breaker:current'").fetchone()
    if gate and gate["value"].get("date") == str(clock.date()):
        return None,"CIRCUIT_BREAKER_ACTIVE"
    if issuer_already_held(conn,latest["snapshot"],active):
        return None,"ISSUER_ALREADY_HELD"
    if scheduled:
        details["scheduled_purchase"] = scheduled
        details["issuer_key"] = issuer
        frozen = snapshot.get("selection_evidence") or {}
        if frozen.get("eligible"):
            proof = entry_price_proof(entry_price_ceiling(snapshot,frozen),mark,total_cents=cost,units=units)
            details["decision_context"]["entry_price"] = proof | {"initiated_by_user":True}
    else:
        problem = revalidate_entry(conn,plan,latest,clock,details,unit,mark,held,units,exposure,capital,cost)
        if problem:
            return None,problem
    if cost > remaining_purchase_capacity(conn,latest["snapshot"],clock,user_order=user_order):
        return None,"ORDER_VOLUME_PARTICIPATION_LIMIT"
    if buy_risk_context is not None:
        from .adaptive_risk import purchase_risk_check
        proof = purchase_risk_check(buy_risk_context,exposure,symbol,details["decision_market_cents"],cost)
        plan["order_risk"] = details["decision_context"]["order_risk"] = proof
        if not proof["allowed"]:
            return None,proof["reason"]
    replay = getattr(conn,"offline_replay",False) and not any(k in snapshot for k in ("data_source_policy","hub_parameters"))
    if not replay and (not positive_ev(snapshot) or not review_snapshot(snapshot)["delivery_allowed"]):
        return None,"MCP_APPROVAL_OR_NET_EV"
    details["risk_authorization"]=dict(net_nav_cents=capital,cash_before_cents=account["cash_cents"],
        purchase_capacity_cents=allowed,turnover_budget_cents=buy_budget,position_before_cents=existing_cost,
        equity_before_cents=exposure["total"],region=region,style=style,directed_allocation=directed_allocation,
        region_limit=REGION_LIMITS[region],style_limit=STYLE_LIMITS[style],position_limit=INDIVIDUAL_LIMIT if held else ENTRY_LIMIT)
    payload = details | dict(quantity=units,amount_cents=cost,region=region,style=style,
                             minimum_purchase_cents=None if user_order else MIN_PURCHASE_CENTS)
    conn.execute("INSERT INTO paper_event VALUES(%s,%s,'BUY',%s,%s,%s)",(key,clock,symbol,cost,Jsonb(payload)))
    from .journal import record_trade
    record_trade(conn,key,notify=not scheduled)
    conn.execute("INSERT INTO paper_lot VALUES(%s,%s,%s,%s,%s,%s,%s,%s,true)",
                 (key,symbol,issuer,units,cost,region,style,plan["analysis_id"]))
    PaperLedger.store_mark(conn,symbol,datetime.fromisoformat(mark["quote"]["observed_at"]),mark)
    conn.execute("UPDATE paper_account SET cash_cents=cash_cents-%s WHERE id=1",(cost,))
    return payload,None


def thesis_exit_proof(conn,plan,clock):
    from .allocation import score
    from .manager import research_price_changes, verified_exit

    latest = conn.execute("""SELECT id,snapshot,as_of FROM analysis WHERE symbol=%s
        ORDER BY as_of DESC,created_at DESC LIMIT 1""",(plan["symbol"],)).fetchone()
    blocked = dict(allowed=False,reason="THESIS_REFRESH_REQUIRED")
    if (not latest or str(latest["id"]) != plan.get("analysis_id")
            or not timedelta(0) <= clock-latest["as_of"] <= timedelta(hours=24)):
        return blocked
    snapshot = latest["snapshot"]
    mark = plan["mark"]
    controls = snapshot.get("controls") or {}
    if (snapshot.get("status") != "COMPLETE" or controls.get("balance") != "PASS"
            or controls.get("conflicting_fields") or mark["quote"]["currency"] != snapshot["quote"]["currency"]):
        return blocked
    price_basis_changed = any(research_price_changes(snapshot,mark))
    if price_basis_changed and "THESIS_REVERSED" in plan["reasons"]:
        return blocked
    signal = score(snapshot,float(mark["quote"]["price"]))
    reason = verified_exit(snapshot,signal,allow_valuation=not price_basis_changed) if signal else None
    if not reason or reason not in plan["reasons"]:
        return dict(allowed=False,reason="EXIT_THESIS_CHANGED")
    return dict(allowed=True,reason=reason,analysis_id=str(latest["id"]),
                quote_at=mark["quote"]["observed_at"],upside=signal["upside"],p10_upside=signal["p10_upside"])


def revalidate_entry(conn,plan,latest,clock,details,unit,mark,held,units,exposure,capital,cost):
    symbol = plan["symbol"]
    from .policy import evaluate
    stored_filters = conn.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
    decision = evaluate(latest["snapshot"],stored_filters["value"] if stored_filters else {},clock=lambda:clock)
    if not decision["eligible"]:
        return "ENTRY_THESIS_NO_LONGER_ELIGIBLE"
    proof = entry_price_proof(entry_price_ceiling(latest["snapshot"], decision),mark,total_cents=cost,units=units)
    plan["entry_price"] = details["decision_context"]["entry_price"] = proof
    details["decision_context"]["alternatives"] = dict(available_options=["BUY","KEEP_CASH"],
        valuation=proof, cash_return_assumption=0)
    if not proof["allowed"]:
        return proof["reason"]
    from .manager import economic_forecast
    original_forecast=(plan.get("forecast") or {}).get("horizons",{}).get("21")
    current_bundle=conn.execute("SELECT value FROM app_config WHERE key='quant_forecast:current'").fetchone()
    current=economic_forecast(latest["snapshot"],stored_filters["value"] if stored_filters else DEFAULT_FILTERS,
        current_bundle["value"] if current_bundle else None,clock)
    if 21 in current.get("rejected_horizons",[]):
        return "FORECAST_OUT_OF_RANGE"
    current21=current.get("horizons",{}).get("21")
    if (current21 or {}).get("model_id")!=(original_forecast or {}).get("model_id"):
        return "FORECAST_CHANGED_AT_FILL"
    if current21:
        if current21["mean_total_return"]-1.64*current21["parameter_standard_error"]<=.003:
            return "FORECAST_NET_EDGE_INSUFFICIENT"
        details["forecast"]=current
        from .capital_decision import assess_order
        economic=assess_order(plan|dict(forecast=current),units,exposure,clock=clock)
        if not economic["allowed"]:
            return "MARGINAL_CAPITAL_NOT_JUSTIFIED"
        details["capital_decision"]=economic
        details["decision_context"]["capital_decision"]=economic
        details["decision_context"]["alternatives"]["capital_decision"]=economic
    if plan.get("purchase_opportunity"):
        from .allocation import score
        from .learning import MODEL_KEY,apply_calibration
        from .opportunities import purchase_opportunity
        snapshot = latest["snapshot"]
        filters = stored_filters["value"] if stored_filters else DEFAULT_FILTERS
        opinion = score(snapshot,float(mark["quote"]["price"]))
        bundle = conn.execute("SELECT value FROM app_config WHERE key=%s",(MODEL_KEY,)).fetchone()
        if opinion is None:
            return "PURCHASE_OPPORTUNITY_CHANGED"
        opinion = apply_calibration(opinion,snapshot,filters,bundle["value"] if bundle else None,clock=clock)
        from .experience import KEY as EXPERIENCE_KEY,apply_experience,lineage
        experience=conn.execute("SELECT value FROM app_config WHERE key=%s",(EXPERIENCE_KEY,)).fetchone()
        opinion=apply_experience(opinion,snapshot,filters,experience["value"] if experience else None,clock=clock)
        details["experience_lineage"]=lineage(snapshot,filters)
        details["issuer_key"]=plan["issuer"]
        details["decision_context"]["metrics"]=opinion
        trade = conn.execute("""SELECT at,kind FROM paper_event WHERE symbol=%s AND at<=%s
            AND kind IN ('BUY','SELL') ORDER BY at DESC,id DESC LIMIT 1""",(symbol,clock)).fetchone()
        purchase = conn.execute("""SELECT l.cost_cents,l.units FROM paper_lot l JOIN paper_event e ON e.id=l.id
            WHERE l.symbol=%s AND e.kind='BUY' AND e.at<=%s ORDER BY e.at DESC,e.id DESC LIMIT 1""",
            (symbol,clock)).fetchone()
        opportunity = purchase_opportunity(snapshot,opinion,held=bool(held),eligible=True,
            last_trade=trade,unit_eur=float(unit),
            last_purchase_unit_eur=purchase["cost_cents"]/100/purchase["units"] if purchase else None)
        if not opportunity["allowed"]:
            return "PURCHASE_OPPORTUNITY_CHANGED"
        if opportunity["max_additional_weight"] is not None and cost>capital*opportunity["max_additional_weight"]:
            return "PURCHASE_OPPORTUNITY_CHANGED"
        details["purchase_opportunity"] = opportunity
        details["learning"] = opinion["learning"]
    return None


def volatility_sale_proof(conn,account,plan,clock,context):
    from .adaptive_risk import volatility_sale_check

    unavailable = dict(allowed=False,reason="VOLATILITY_COMPARISON_UNAVAILABLE")
    if not context:
        return unavailable
    (assets,returns),cutoff = context
    exposure = exposure_state(conn,account,clock,override_symbol=plan["symbol"],override_mark=plan["mark"])
    symbols = [asset.symbol for asset in assets]
    if not exposure or exposure["capital"] <= 0 or set(exposure["symbols"])-set(symbols) or plan["symbol"] not in symbols:
        return unavailable
    recent = conn.execute("""SELECT 1 FROM paper_event WHERE kind='SELL' AND symbol=%s
        AND at >= %s::date AND payload->'reasons' ? 'VOLATILITY_TARGET_REDUCTION' LIMIT 1""",
        (plan["symbol"],cutoff)).fetchone()
    weights = [exposure["symbols"].get(symbol,0)/exposure["capital"] for symbol in symbols]
    quantity = plan["current_units"]-plan["target_units"]
    reduction = min(exposure["symbols"].get(plan["symbol"],0),
                    cents(Decimal(plan["mark"]["unit_eur"])*quantity))/exposure["capital"]
    return volatility_sale_check(returns,weights,symbols.index(plan["symbol"]),reduction,cooling_down=bool(recent))


def commit_cycle(db,run,summary,plans,*,risk_context=None):
    from .batch import BATCH_VERSION,solve_purchases,apply_purchases,try_minimum_entry
    from .rotation import assess_rotation,mandatory_reduction,sale_comparison
    with db.transaction() as conn:
        account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
        existing = conn.execute("SELECT summary FROM manager_run WHERE id=%s",(run,)).fetchone()
        if existing:
            return existing["summary"]
        live = bool(account and db.settings.launch_authority and account["write_authority"]
                    and account["enabled"] and account["managed"])
        conn.execute("INSERT INTO manager_run(id,summary) VALUES(%s,%s)",(run,Jsonb(summary)))
        if risk_context and account:
            from .adaptive_risk import conditional_scenarios
            conditional,_ = conditional_scenarios(risk_context[1])
            summary["current_book_risk"] = book_risk(exposure_state(conn,account,now()),risk_context,conditional)
        controls = summary.get("risk_controls") or {}
        guard = summary.get("portfolio_guard") or {}
        if controls.get("breaker_active"):
            latch = dict(date=summary["at"][:10],equity_cap=controls["equity_cap"])
            conn.execute("""INSERT INTO app_config(key,value) VALUES('intraday_breaker:current',%s)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()
                WHERE app_config.value->>'date' < excluded.value->>'date'""",(Jsonb(latch),))
        counts = Counter()
        deployment = summary.get("deployment") or {}
        macro = summary.get("macro_regime") or {}
        equity_cap = min(1.,macro.get("equity_cap",1.))
        buy_budget = (deployment.get("cycle_buy_budget_cents",0) if deployment.get("status") in {"BUILDING","BEHIND_DEADLINE"}
                      else int(summary["capital_cents"]*TOTAL_TURNOVER))
        outcomes = {}
        cutoff = controls.get("recent_trim_cutoff")
        sale_risk_context = (risk_context,cutoff) if risk_context and cutoff else None
        for plan in plans:
            if plan["action"] in {"EXIT","TRIM","FREE_CALL"}:
                reason = holding_sale_reason(conn,plan,now())
                if reason and reason!="POSITION_CHANGED":
                    plan.update(action="HOLD",target_units=plan["current_units"],
                                target_weight=plan.get("current_weight"),purchase_allowed=False)
                    plan["reasons"] = [reason,*plan["reasons"]]

        def execute(plan,budget=None):
            nonlocal account
            action = plan["action"]
            key = f"MANAGED:{run}:{plan['symbol']}"
            status, reason, movement = "OBSERVED",None,None
            if action not in {"HOLD","WAIT"}:
                if live:
                    extra = {"ticket_context":(risk_context,equity_cap)} if risk_context and plan.get("ticket_rounding") else {}
                    if sale_risk_context:
                        extra["sale_risk_context"] = sale_risk_context
                    if risk_context and action in {"BUY","OVERWEIGHT"}:
                        extra["buy_risk_context"] = risk_context
                    movement,reason = managed_order(conn,account,key,plan,summary["capital_cents"],budget,**extra)
                    account = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
                else:
                    reason = "MANAGER_PAUSED_OR_READ_ONLY"
                status = "EXECUTED" if movement else "DEFERRED"
            outcomes[plan["symbol"]] = status,reason,movement
            return movement

        if summary.get("allocation_engine")!=BATCH_VERSION:
            for plan in sorted(plans,key=lambda row:(row["action"] not in {"EXIT","TRIM","FREE_CALL"},
                                                       -(row.get("metrics") or {}).get("score",0),row["symbol"])):
                movement = execute(plan,buy_budget)
                if movement and plan["action"] in {"BUY","OVERWEIGHT"}:
                    buy_budget -= movement["amount_cents"]
        else:
            exposure = exposure_state(conn,account,now())
            sellers,optional = [],[]
            for plan in plans:
                if plan["action"] in {"EXIT","TRIM","FREE_CALL"}:
                    (sellers if mandatory_reduction(plan,summary,exposure) else optional).append(plan)
            sale_turnover = 0
            for plan in sellers:
                movement = execute(plan)
                if movement:
                    sale_turnover += int(Decimal(plan["mark"]["unit_eur"])*100*movement["quantity"])
            buyers = [p for p in plans if p.get("purchase_allowed")]
            stored = conn.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
            filters = stored["value"] if stored else {}
            approved = []
            for plan in optional:
                if "LOW_REMAINING_UPSIDE" in plan["reasons"]:
                    comparison = sale_comparison(conn,plan,now())
                    plan["cash_comparison"] = comparison
                    if comparison.get("positive_cash_advantage"):
                        plan["sell_to_cash"] = True
                        movement = execute(plan)
                        if movement:
                            sale_turnover += comparison["sale"]["market_cents"]
                        continue
                proof = assess_rotation(conn,plan,buyers,now(),filters)
                plan["rotation"] = proof
                if proof["status"]=="APPROVED":
                    target = next(p for p in buyers if p["symbol"]==proof["buyer_symbol"])
                    plan["rotation_target"] = {k:v for k,v in target.items() if k not in {"execution","rotation_target"}}
                    approved.append(plan)
                    plan["reasons"].append("AFTER_TAX_ROTATION_ADVANTAGE")
                else:
                    plan.update(action="HOLD",target_units=plan["current_units"],target_weight=plan.get("current_weight"))
                    plan["reasons"].append(proof["reason"])

            def allocate_and_execute(credit,extra_sale_turnover=0):
                exposure = exposure_state(conn,account,now())
                clock = now()
                blocked = {p["symbol"]:order_quote_reason(p["mark"],clock) for p in buyers}
                open_buyers = [p for p in buyers if blocked[p["symbol"]] is None]
                candidates = open_buyers or [p for p in buyers if blocked[p["symbol"]]=="SESSION_NOT_OPEN"]
                for plan in buyers:
                    plan.pop("ticket_rounding",None)
                    plan.pop("capital_decision",None)
                    row = conn.execute("SELECT snapshot FROM analysis WHERE id=%s",(plan["analysis_id"],)).fetchone()
                    plan["liquidity_budget_cents"] = remaining_purchase_capacity(conn,row["snapshot"],clock) if row else 0
                turnover_limit = (summary.get("optimizer") or {}).get("turnover_limit",TOTAL_TURNOVER)
                headroom = max(0,int(summary["capital_cents"]*turnover_limit)-sale_turnover-extra_sale_turnover)
                budget = min(buy_budget+credit,headroom)
                available = account["cash_cents"]-account["reserve_cents"]
                if any("continuous_weight" in p for p in candidates):
                    # Rounding individual tickets cannot inflate the aggregate buy plan.
                    planned = sum(max(0,(p.get("continuous_weight",p.get("desired_weight")) or 0)
                                      - p["current_weight"]) for p in candidates if p.get("purchase_allowed"))
                    budget = min(budget,round(planned*summary["capital_cents"]))
                batch = solve_purchases(candidates,exposure,available,budget,clock=clock)
                if (risk_context and exposure and budget>=MIN_PURCHASE_CENTS and not batch["orders"]
                        and not (controls.get("breaker_active") or guard.get("risk_stop") or guard.get("unknown_held_risk")
                                 or guard.get("marks_complete") is False) and controls.get("target_exposure_scale",1)<1):
                    rounded = try_minimum_entry(open_buyers,exposure,available,budget,clock,risk_context,equity_cap)
                    if rounded:
                        blockers = {symbol:reason for symbol,reason in batch.get("purchase_blockers",{}).items()
                                    if symbol not in rounded["orders"]}
                        batch = rounded | {"purchase_blockers":blockers}
                excluded = {p["symbol"] for p in buyers}-{p["symbol"] for p in candidates}
                batch.setdefault("purchase_blockers",{}).update({symbol:blocked[symbol] for symbol in excluded})
                apply_purchases(plans,batch,summary["capital_cents"])
                summary["joint_allocation"] = batch
                remaining = budget
                for plan in sorted(buyers,key=lambda p:(
                        -((p.get("capital_decision") or {}).get("certainty_equivalent_eur") or 0),
                        -(p.get("metrics") or {}).get("score",0),p["symbol"])):
                    movement = execute(plan,remaining)
                    if movement:
                        remaining -= movement["amount_cents"]
                return batch

            # A discretionary substitution is atomic: a rejected or changed buy
            # cannot leave behind a sale made solely to finance that substitution.
            conn.execute("SAVEPOINT rotation_batch")
            credit,extra_turnover = 0,0
            failed = False
            for plan in approved:
                movement = execute(plan)
                if live and not movement:
                    failed = True
                    break
                if movement:
                    credit += movement["proceeds_cents"]-movement["incremental_reserve_cents"]
                    extra_turnover += int(Decimal(plan["mark"]["unit_eur"])*100*movement["quantity"])
            batch = allocate_and_execute(credit,extra_turnover) if not failed else None
            if live and approved:
                required = Counter()
                for plan in approved:
                    required[plan["rotation"]["buyer_symbol"]] += plan["rotation"]["buyer_units_required"]
                for symbol,units in required.items():
                    movement = outcomes.get(symbol,(None,None,None))[2]
                    if not movement or movement.get("quantity",0)<units:
                        failed = True
                if any(outcomes.get(p["symbol"],(None,None,None))[2] is None
                       for p in buyers if p["action"] in {"BUY","OVERWEIGHT"}):
                    failed = True
            if failed:
                conn.execute("ROLLBACK TO SAVEPOINT rotation_batch")
                account = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
                for plan in approved:
                    outcomes.pop(plan["symbol"],None)
                    plan.update(action="HOLD",target_units=plan["current_units"],target_weight=plan.get("current_weight"))
                    plan["rotation"]["status"] = "DEFERRED"
                    plan["reasons"].append("ROTATION_BATCH_NOT_EXECUTED")
                for plan in buyers:
                    outcomes.pop(plan["symbol"],None)
                allocate_and_execute(0)
                summary["joint_allocation"]["rotation_rolled_back"] = True
            conn.execute("RELEASE SAVEPOINT rotation_batch")
            summary["rotation_policy"] = "after-tax-rotation-1"

        for plan in plans:
            status,reason,movement = outcomes.get(plan["symbol"],("OBSERVED",None,None))
            plan |= {"settlement_reason":reason,"execution":movement}
            action = plan["action"]
            conn.execute("INSERT INTO manager_decision VALUES(%s,%s,%s,%s,%s,%s)",
                         (run,plan["symbol"],plan.get("analysis_id"),action,status,Jsonb(plan)))
            counts[status]+=1
        deployment["planned_purchases_cents"] = sum(p.get("purchase_preview",{}).get("total_cents",0) for p in plans)
        deployment["unplanned_due_cents"] = max(0,deployment.get("cycle_buy_budget_cents",0)-deployment["planned_purchases_cents"])
        deployment["blockers"] = sorted({r for p in plans if p["action"] in {"WAIT","HOLD"} for r in p["reasons"]}
                                       | {reason for _,reason,_ in outcomes.values() if reason})
        summary |= {"counts":dict(counts),"live_authority":live}
        summary["opportunity_flow"]=dict(version="opportunity-process-1",
            eligible_candidates=summary.get("eligible_candidates",0),
            fixed_thesis_pending=len((summary.get("portfolio_guard") or {}).get("isolated_evidence",[])),
            purchase_intents=sum(bool(p.get("purchase_allowed")) for p in plans),
            sized_purchases=sum(p["action"] in {"BUY","OVERWEIGHT"} for p in plans),
            executed_purchases=sum(bool(outcomes.get(p["symbol"],(None,None,None))[2]) for p in plans if p["action"] in {"BUY","OVERWEIGHT"}),
            deferred_purchases=sum(outcomes.get(p["symbol"],(None,None,None))[0]=="DEFERRED" for p in plans if p["action"] in {"BUY","OVERWEIGHT"}),
            hard_risk_block=bool(guard.get("risk_stop") or guard.get("unknown_held_risk") or
                                 guard.get("marks_complete") is False),
            allocation_floor_enforced=False)
        if risk_context and account:
            exposure = exposure_state(conn,account,now())
            executed = summary["executed_risk"] = book_risk(exposure,risk_context,conditional)
            if executed["status"] == "AVAILABLE":
                from .diagnostics import risk_diagnostics
                weights = executed["weights"]
                summary["risk_diagnostics"] = risk_diagnostics(risk_context[1],list(weights),list(weights.values()))
                before = summary["current_book_risk"]
                if before["status"] == "AVAILABLE":
                    executed["es95_change"] = executed["es95_daily"] - before["es95_daily"]
                    executed["worst_es95_change"] = executed["worst_es95"] - before["worst_es95"]
        conn.execute("UPDATE manager_run SET summary=%s WHERE id=%s",(Jsonb(summary),run))
    return summary


def book_risk(exposure,context,conditional):
    from .allocation import tail_risk

    assets,returns = context
    symbols = [asset.symbol for asset in assets]
    if not exposure or exposure["capital"]<=0 or set(exposure["symbols"])-set(symbols):
        return dict(status="INCOMPLETE",reason="Faltan series o marcas para las posiciones del libro")
    weights = [exposure["symbols"][symbol]/exposure["capital"] for symbol in symbols]
    historical = tail_risk(returns,weights)
    adjusted_es = tail_risk(conditional,weights)["es95_daily"]
    return historical | dict(status="AVAILABLE",observations=len(returns),
        weights=dict(zip(symbols,weights)),capital_cents=exposure["capital"],
        conditional_es95=adjusted_es,worst_es95=max(historical["es95_daily"],adjusted_es),
        basis="Pesos del libro sobre NAV de riesgo e intervalos históricos comunes en EUR")
