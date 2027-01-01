"""FIFO/tax-aware opportunity hurdles, with explicit model rather than return claims."""
from datetime import datetime,timedelta
from decimal import Decimal
from math import isfinite

from .capital import affordable_buy_units,trade_amount
from .ledger import fifo_allocation,sale_lots,tax_scenario,taxable_profits,TAX_TIMEZONE,MIN_PURCHASE_CENTS,whole_shares
from .policy import evaluate_live as evaluate,entry_price_ceiling,entry_price_proof,REGION_LIMITS,STYLE_LIMITS
from .liquidity import remaining_purchase_capacity


ROTATION_VERSION = "after-tax-rotation-1"
MODEL_HURDLE = .02


def sale_preview(conn,plan,clock):
    units = plan["current_units"]-plan["target_units"]
    unit = Decimal(plan["mark"]["unit_eur"])
    return sale_projection(sale_lots(conn,plan["symbol"]),unit,units,taxable_profits(conn),clock)


def sale_comparison(conn,plan,clock):
    preview = sale_preview(conn,plan,clock)
    metrics = plan.get("metrics") or {}
    upside = metrics.get("upside")
    feedback = None
    if "LOW_REMAINING_UPSIDE" in plan["reasons"] and not plan.get("rotation_target"):
        from .allocation import score
        latest = conn.execute("""SELECT id,snapshot,as_of FROM analysis WHERE symbol=%s
            ORDER BY as_of DESC,created_at DESC LIMIT 1""",(plan["symbol"],)).fetchone()
        if (not latest or str(latest["id"])!=plan.get("analysis_id") or
                not timedelta(0)<=clock-latest["as_of"]<=timedelta(hours=24)):
            upside = None
        else:
            snapshot = latest["snapshot"]
            checked = score(snapshot,float(plan["mark"]["quote"]["price"]))
            upside = checked["upside"] if checked else None
            feedback = sale_learning_proof(conn,plan,clock,"CASH",snapshot=snapshot)
    result = cash_comparison(preview,upside,rotation=plan.get("rotation"))
    if feedback:
        hurdle = round(preview["market_cents"]*feedback["additional_hurdle"])
        result.update(learning=feedback,cash_hurdle_cents=hurdle,
                      positive_cash_advantage=result.get("cash_advantage_cents",0)>hurdle)
    return result


def cash_comparison(preview,upside,*,rotation=None):
    result = dict(available_options=["HOLD","SELL_TO_CASH"],sale=preview,cash_return_assumption=0,
                  cash_cents=preview["available_proceeds_cents"],positive_cash_advantage=False)
    if upside is not None and isfinite(upside):
        retained = round(preview["market_cents"]*(1+upside))
        advantage = preview["available_proceeds_cents"]-retained
        result.update(hold_model_value_cents=retained, cash_advantage_cents=advantage,
                      positive_cash_advantage=advantage>0)
    if rotation:
        result["available_options"].append("ROTATE")
        result["rotation"] = rotation
    return result


def sale_projection(lots,unit,units,profits,clock):
    """Pure FIFO/tax economics, shared by settlement and isolated replay."""
    _,gross,fee = trade_amount(unit,units,is_buy=False)
    basis = sum(amount for _,_,amount in fifo_allocation(lots,units))
    year = clock.astimezone(TAX_TIMEZONE).year
    reserve = tax_scenario(profits | {year:profits.get(year,0)+max(0,gross-fee-basis)})-tax_scenario(profits)
    return dict(units=units,market_cents=int(unit*units*100),gross_cents=gross,fee_cents=fee,
                fifo_basis_cents=basis,incremental_tax_reserve_cents=reserve,available_proceeds_cents=gross-fee-reserve)


def rotation_proposal(seller_snapshot,seller,preview,buyer_snapshot,buyer,capacity,*,feedback=None):
    seller_multiple,_=value_multiples(seller_snapshot,seller)
    _,conservative=value_multiples(buyer_snapshot,buyer)
    if seller_multiple is None or conservative is None or conservative<=0:
        return None
    retained=preview["market_cents"]*seller_multiple
    unit=Decimal(buyer["mark"]["unit_eur"])
    capacity=min(capacity,preview["available_proceeds_cents"])
    wanted=max(0,buyer.get("desired_weight",0)-buyer.get("current_weight",0))
    desired_cents=int(wanted*seller["capital_cents"])
    maximum=min(int(capacity/(unit*100)),int(desired_cents/(unit*100)))
    units=affordable_buy_units(unit,maximum,capacity)
    if units<whole_shares(MIN_PURCHASE_CENTS,unit):
        return None
    _,gross,fee=trade_amount(unit,units,is_buy=True)
    replacement=float(unit*units*100)*conservative+preview["available_proceeds_cents"]-gross-fee
    advantage=replacement-retained
    fraction=MODEL_HURDLE+(feedback or {}).get("additional_hurdle",0.)
    hurdle=preview["market_cents"]*fraction
    if advantage<=hurdle:
        return None
    return dict(version=ROTATION_VERSION,status="APPROVED",reason="AFTER_TAX_ROTATION_ADVANTAGE",
        sale=preview,seller_analysis_id=seller["analysis_id"],buyer_symbol=buyer["symbol"],
        buyer_analysis_id=buyer["analysis_id"],buyer_units_required=units,
        retained_model_cents=retained,conservative_replacement_model_cents=replacement,
        model_advantage_cents=advantage,hurdle_cents=hurdle,hurdle_fraction=fraction,learning=feedback,
        buyer_stress_multiple=conservative,
        interpretation="Ventaja entre valores de modelo tras FIFO, gastos y reserva fiscal; no rentabilidad esperada")


def value_multiples(snapshot,plan):
    v = snapshot.get("valuation") or {}
    comparison = v.get("assumptions",{}).get("comparison_price")
    original = float(snapshot["quote"]["price"])
    current = float(plan["mark"]["quote"]["price"])
    multiple = (1+v["upside"])*original/current if v.get("upside") is not None else None
    p10 = (v.get("uncertainty") or {}).get("p10")
    if comparison is None and snapshot.get("reporting_currency")==snapshot["quote"]["currency"]:
        comparison = original
    stressed = p10/(comparison*current/original) if p10 is not None and comparison and comparison>0 else None
    if multiple is None or not isfinite(multiple) or multiple<=0:
        return None,None
    return multiple,min(multiple,stressed) if stressed is not None and isfinite(stressed) else None


def sale_learning_proof(conn,plan,clock,strategy,*,snapshot=None,filters=None):
    from .experience import SALE_KEY,SALE_SCOPES,lineage,sale_feedback
    metrics = plan.get("metrics")
    if not metrics or not plan.get("analysis_id"):
        return None
    if snapshot is None:
        row = conn.execute("""SELECT id,snapshot FROM analysis WHERE symbol=%s ORDER BY as_of DESC,created_at DESC LIMIT 1""",
                           (plan["symbol"],)).fetchone()
        if not row or str(row["id"])!=plan["analysis_id"]:
            return None
        snapshot = row["snapshot"]
    if filters is None:
        stored = conn.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
        filters = stored["value"] if stored else {}
    bundle = conn.execute("SELECT value FROM app_config WHERE key=%s",(SALE_KEY,)).fetchone()
    return sale_feedback(snapshot,metrics,filters,bundle["value"] if bundle else None,strategy,clock=clock) | {
        "lineage":lineage(snapshot,filters,SALE_SCOPES[strategy])}


def assess_rotation(conn,seller,buyers,clock,filters):
    from .settlement import order_quote_reason
    result = dict(version=ROTATION_VERSION,status="REJECTED",reason="ROTATION_NO_NET_ADVANTAGE",
                  interpretation="Ventaja entre valores de modelo tras FIFO, gastos y reserva fiscal; no rentabilidad esperada",
                  hurdle_fraction=MODEL_HURDLE)
    if order_quote_reason(seller["mark"],clock):
        return result | {"reason":"ROTATION_EXECUTION_WINDOW"}
    row = conn.execute("SELECT id,snapshot FROM analysis WHERE symbol=%s ORDER BY as_of DESC,created_at DESC LIMIT 1",
                       (seller["symbol"],)).fetchone()
    if not row or str(row["id"])!=seller.get("analysis_id"):
        return result | {"reason":"ANALYSIS_CHANGED_OR_UNAVAILABLE"}
    from finding_alphas.research.service import RESEARCH_VERSION
    from finding_alphas.research.security import snapshot_security
    snapshot = row["snapshot"]
    control = snapshot.get("controls") or {}
    fiscal_age = control.get("fiscal_age_days")
    if (snapshot.get("version")!=RESEARCH_VERSION or snapshot.get("status")!="COMPLETE"
            or not timedelta(0)<=clock-datetime.fromisoformat(snapshot["as_of"])<=timedelta(hours=24)
            or control.get("balance")!="PASS" or control.get("conflicting_fields")
            or fiscal_age is None or not 0<=fiscal_age<=550
            or snapshot.get("information_audit",{}).get("blocking")
            or not snapshot_security(snapshot)["common_equity_model_allowed"]):
        return result | {"reason":"ROTATION_MODEL_EVIDENCE_MISSING"}
    seller_multiple,_ = value_multiples(row["snapshot"],seller)
    if seller_multiple is None:
        return result | {"reason":"ROTATION_MODEL_EVIDENCE_MISSING"}
    preview = sale_preview(conn,seller,clock)
    feedback = sale_learning_proof(conn,seller,clock,"ROTATE",snapshot=snapshot,filters=filters)
    best = None
    for buyer in buyers:
        if buyer["symbol"]==seller["symbol"] or not buyer.get("purchase_allowed") or not buyer.get("mark"):
            continue
        if order_quote_reason(buyer["mark"],clock):
            continue
        row = conn.execute("SELECT id,snapshot FROM analysis WHERE symbol=%s ORDER BY as_of DESC,created_at DESC LIMIT 1",
                           (buyer["symbol"],)).fetchone()
        if not row or str(row["id"])!=buyer.get("analysis_id"):
            continue
        decision = evaluate(row["snapshot"],filters,clock=lambda:clock,offline_replay=getattr(conn,"offline_replay",False))
        if not decision["eligible"]:
            continue
        proposal=rotation_proposal(snapshot,seller,preview,row["snapshot"],buyer,
                                   remaining_purchase_capacity(conn,row["snapshot"],clock),feedback=feedback)
        if not proposal:
            continue
        units = proposal["buyer_units_required"]
        _,gross,fee = trade_amount(Decimal(buyer["mark"]["unit_eur"]),units,is_buy=True)
        entry = entry_price_proof(entry_price_ceiling(row["snapshot"],decision),buyer["mark"],total_cents=gross+fee,units=units)
        if not entry["allowed"]:
            continue
        proposal["entry_price"] = entry
        if best is None or proposal["model_advantage_cents"]>best["model_advantage_cents"]:
            best=proposal
    return best or result


def mandatory_reduction(plan,summary,exposure):
    if plan["action"]=="FREE_CALL" or (summary.get("portfolio_guard") or {}).get("risk_stop"):
        return True
    hard = {"THESIS_REVERSED","NEGATIVE_CASH_AND_DRAWDOWN","POSITION_CONCENTRATION_BREACH",
            "RECOVER_DEPLOYED_CAPITAL","VOLATILITY_TARGET_REDUCTION","CIRCUIT_BREAKER_REDUCTION"}
    if hard.intersection(plan["reasons"]):
        return True
    if not exposure:
        return False
    capital = exposure["capital"]
    return (exposure["regions"].get(plan.get("region"),0)>capital*REGION_LIMITS.get(plan.get("region"),1)
         or exposure["styles"].get(plan.get("style"),0)>capital*STYLE_LIMITS.get(plan.get("style"),1))
