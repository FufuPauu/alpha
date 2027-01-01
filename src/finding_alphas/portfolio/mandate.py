"""Explicit deployment mandate; deadlines intensify research, never waive eligibility."""
from datetime import datetime, timedelta
from decimal import Decimal
from math import ceil

from finding_alphas.db import Jsonb
from .accounting import TRADE_CASH_SQL

MANDATE_VERSION = "ACTIVE_DEPLOYMENT_1"
MAX_EQUITY_WEIGHT = .95
MAX_POSITION_WEIGHT = .155
ENTRY_WEIGHT = .10
DEPLOY_FRACTION = .80  # Greater than the requested minimum of 75% of starting available cash.
DEADLINE_DAYS = 13
REGION_LIMITS = {"EUROPE":.65,"USA":.65,"EMERGING":.25}
STYLE_LIMITS = {"VALUE":.80,"LARGE":.60,"SMALL_MID":.60}
BATCH_LOOKAHEAD_HOURS = 24


def minimum_cash_cents(capital):
    return max(0,ceil(Decimal(capital)*(1-Decimal(str(MAX_EQUITY_WEIGHT)))))


def cash_readout(nav, deployment, review):
    """Reconcile available cash now with the outcome of the last autonomous review."""
    if not nav:
        return None
    available = nav["available_cents"]
    capital = nav["risk_nav_cents"] or nav["net_nav_cents"]
    floor = minimum_cash_cents(capital) if capital is not None else None
    floor_funded = min(available, floor) if floor is not None else None
    remaining = deployment.get("remaining_cents")
    toward_target = (min(remaining, available-floor_funded)
                     if remaining is not None and floor_funded is not None else None)
    review = review or {}
    summary = review.get("summary") or {}
    guard = summary.get("portfolio_guard") or {}
    controls = summary.get("risk_controls") or {}
    flow = summary.get("opportunity_flow") or {}
    batch = summary.get("joint_allocation") or {}
    return dict(captured_at=nav["captured_at"], reviewed_at=review.get("at"),
        available_cents=available, total_cash_cents=nav["cash_cents"], tax_reserve_cents=nav["reserved_cents"],
        available_weight=available/nav["net_nav_cents"] if (nav["net_nav_cents"] or 0)>0 else None,
        minimum_cash_cents=floor, funded_minimum_cash_cents=floor_funded,
        cash_for_remaining_target_cents=toward_target,
        cash_above_mandate_cents=available-floor_funded-toward_target if toward_target is not None else None,
        remaining_target_cents=remaining, mandate_status=deployment.get("status"),
        review_budget_cents=batch.get("budget_cents"), review_planned_cents=batch.get("spend_cents"),
        blocker=guard.get("buy_blocker") or guard.get("allocation_blocker"),
        current_volatility=controls.get("recent_current_volatility"),
        target_volatility=controls.get("target_annual_volatility"),
        reviews=summary.get("candidate_reviews"), eligible=flow.get("eligible_candidates",summary.get("eligible_candidates")),
        sized=flow.get("sized_purchases"), executed=flow.get("executed_purchases"), deferred=flow.get("deferred_purchases"))


def deployment_state(db,nav,clock,*,initialize=True):
    if not nav or nav.get("net_nav_cents") is None:
        return {"status":"AWAITING_NAV","version":MANDATE_VERSION}
    initial = dict(version=MANDATE_VERSION,started_at=clock.isoformat(),
                   deadline=(clock+timedelta(days=DEADLINE_DAYS)).isoformat(),
                   starting_available_cents=nav["available_cents"],target_fraction=DEPLOY_FRACTION)
    with db.transaction() as conn:
        if initialize:
            conn.execute("""INSERT INTO app_config(key,value) VALUES('deployment_mandate',%s)
                            ON CONFLICT(key) DO NOTHING""",(Jsonb(initial),))
        row = conn.execute("SELECT value FROM app_config WHERE key='deployment_mandate'").fetchone()
        if not row:
            return dict(status="PENDING_INITIALIZATION",version=MANDATE_VERSION,max_position_weight=MAX_POSITION_WEIGHT)
        campaign = row["value"]
        started = datetime.fromisoformat(campaign["started_at"])
        flow = conn.execute(f"""SELECT coalesce(sum(
                         (CASE WHEN kind='BUY' THEN 1 ELSE -1 END)*({TRADE_CASH_SQL})),0) AS deployed,
                         count(*) FILTER(WHERE kind='BUY') AS purchases
                         FROM paper_event WHERE at BETWEEN %s AND %s AND kind IN ('BUY','SELL')""",(started,clock)).fetchone()
    available = campaign["starting_available_cents"]
    target = ceil(available*campaign["target_fraction"])
    deployed = max(0,int(flow["deployed"]))
    elapsed = max(0,(clock-started).total_seconds())
    pace = min(1,.12+.88*elapsed/(11*86400))
    due = ceil(target*pace)
    deficit = max(0,due-deployed)
    batch_pace = min(1,.12+.88*(elapsed+BATCH_LOOKAHEAD_HOURS*3600)/(11*86400))
    batch_due = ceil(target*batch_pace)
    # Advance at most one day of the unchanged campaign, only when already behind
    # the current pace. Repeated reviews cannot repeatedly spend the same allowance.
    batch_deficit = max(0,batch_due-deployed) if deficit else 0
    capital = nav["net_nav_cents"]
    equity = nav["observed_holdings_cents"]
    budget = max(0,min(batch_deficit,nav["available_cents"]-minimum_cash_cents(capital),ceil(capital*.12)))
    complete = deployed>=target
    deadline = datetime.fromisoformat(campaign["deadline"])
    return campaign | dict(status="COMPLETE" if complete else "BEHIND_DEADLINE" if clock>=deadline else "BUILDING",
        target_cash_cents=target,net_deployed_cents=deployed,
        deployed_fraction=deployed/available if available else 1,remaining_cents=max(0,target-deployed),
        due_by_now_cents=due,pace_deficit_cents=deficit,cycle_buy_budget_cents=budget,
        batch_due_cents=batch_due,batch_lookahead_hours=BATCH_LOOKAHEAD_HOURS,
        advance_allowance_cents=max(0,budget-deficit),
        target_equity_weight=min(MAX_EQUITY_WEIGHT,(equity+budget*.995)/capital) if capital else 0,
        final_equity_weight=min(MAX_EQUITY_WEIGHT,(equity+max(0,target-deployed))/capital) if capital else 0,
        equity_weight=equity/capital if capital else 0,max_position_weight=MAX_POSITION_WEIGHT,
        max_equity_weight=MAX_EQUITY_WEIGHT,days_remaining=max(0,(deadline-clock).total_seconds()/86400),
        purchase_count=flow["purchases"],cash_measure="Compras menos ventas, incluidos costes; no plusvalías de mercado",
        allocation_floor_enforced=False,decision_mode="OPPORTUNITY_DRIVEN",
        constraint="Solo candidatas elegibles, datos vigentes y órdenes verificadas en sesión abierta")
