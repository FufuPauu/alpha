"""User-directed, session-bound purchases in the simulated ledger."""
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from finding_alphas.adapters.http import SourceError
from finding_alphas.db import now
from finding_alphas.jobs.queue import MAX_ATTEMPTS
from finding_alphas.market_data.identity import VERIFIED_LISTINGS, listing_isin
from finding_alphas.market_data.models import number
from finding_alphas.research.macro_regime import KEY as MACRO_KEY
from finding_alphas.research.security import snapshot_security
from .allocation import ACCOUNT_STOP, SECTOR_LIMIT
from .capital import affordable_buy_units, trade_amount
from .ledger import MAX_ORDER_UNITS, MIN_PURCHASE_CENTS, issuer_key
from .liquidity import purchase_capacity_cents, remaining_purchase_capacity
from .policy import STRATEGIES, region_of
from .settlement import entry_headroom, exposure_state, managed_order, order_quote_reason


MARKETS = {
    ".MC": ("ES", "XMAD", ZoneInfo("Europe/Madrid")),
    ".DE": ("DE", "XETR", ZoneInfo("Europe/Berlin")),
    ".MI": ("IT", "XMIL", ZoneInfo("Europe/Rome")),
}
RETRY_DELAYS = (600, 1800, 3600, 5400)
TEMPORARY = {"QUOTE_UNAVAILABLE", "SESSION_NOT_OPEN", "QUOTE_EXPIRED", "FX_EXPIRED",
             "PORTFOLIO_MARKS_INCOMPLETE", "ANALYSIS_CHANGED_OR_UNAVAILABLE"}


def purchase_listings(clock):
    rows = []
    for symbol,(isin,source) in sorted(VERIFIED_LISTINGS.items()):
        market = MARKETS.get(symbol[symbol.rfind("."):])
        if not market:
            continue
        _,_,zone = market
        local = clock.astimezone(zone)
        session = local.date()+timedelta(days=int(local.time()>=time(17,30)))
        while session.weekday()>=5:
            session += timedelta(days=1)
        rows.append(dict(symbol=symbol,isin=isin,source=source,session_date=str(session)))
    return rows


def schedule_purchase(db, queue, *, symbol, session_date, maximum_cents, minimum_cents=None, units=None,
                      target_position=False, request_id):
    listing = VERIFIED_LISTINGS.get(symbol)
    if not listing or symbol[symbol.rfind("."):] not in MARKETS:
        raise ValueError("Se requiere una acción en EUR con ficha oficial de cotización verificada.")
    if units is None:
        if minimum_cents is None:
            minimum_cents = maximum_cents if target_position else MIN_PURCHASE_CENTS
        floor = 1 if target_position else MIN_PURCHASE_CENTS
        if not floor<=minimum_cents<=maximum_cents:
            raise ValueError("La horquilla de compra es incompatible con el presupuesto indicado.")
    elif minimum_cents is not None:
        raise ValueError("Indica el número de acciones y un importe máximo con gastos.")
    if target_position and units is not None:
        raise ValueError("Elige un importe objetivo o un número de acciones.")
    country,mic,zone = MARKETS[symbol[symbol.rfind("."):]]
    start = datetime.combine(session_date,time(9,16),zone)
    end = datetime.combine(session_date,time(17,30),zone)
    if session_date.weekday()>=5 or now()>=end:
        raise ValueError("Elige una fecha laborable con sesión aún pendiente.")
    account = db.one("SELECT write_authority FROM paper_account WHERE id=1")
    if not db.settings.launch_authority or not account or not account["write_authority"]:
        raise ValueError("El libro está en solo lectura.")
    payload = dict(symbol=symbol,isin=listing[0],listing_source=listing[1],
                   country=country,mic=mic,exchange_timezone=zone.key,
                   session_date=str(session_date),starts_at=start.isoformat(),expires_at=end.isoformat(),
                   maximum_cents=maximum_cents)
    if units is None:
        payload["minimum_cents"] = minimum_cents
    else:
        payload["units"] = units
    if target_position:
        payload["target_position"] = True
    job = queue.enqueue("paper_buy",payload,f"scheduled-paper-buy:{request_id}",priority=15,due_at=start)
    if job["payload"]!=payload:
        raise ValueError("Identificador reutilizado para otra compra.")
    return job


def _stop_or_retry(job, reason, *, retry_after=0):
    expiry = datetime.fromisoformat(job["payload"]["expires_at"])
    attempt = job["attempts"]
    if (reason in TEMPORARY and 1<=attempt<MAX_ATTEMPTS
            and now()+timedelta(seconds=max(retry_after,RETRY_DELAYS[attempt-1])+10)<expiry):
        raise SourceError("paper_buy",reason,retry_after=max(retry_after,RETRY_DELAYS[attempt-1]))
    return dict(status="EXPIRED" if reason=="SESSION_WINDOW_EXPIRED" else "BLOCKED",reason=reason)


def settle_scheduled_purchase(ledger, job):
    db,order = ledger.db,job["payload"]
    symbol = order["symbol"]
    requested_units = order.get("units")
    directed_units = requested_units is not None
    target_position = bool(order.get("target_position"))
    user_order = directed_units or target_position
    key = f"USER_BUY:{job['id']}"
    prior = db.one("SELECT payload FROM paper_event WHERE id=%s",(key,))
    if prior:
        return dict(status="EXECUTED",event_id=key,fill=prior["payload"])
    clock = now()
    start,expiry = (datetime.fromisoformat(order[field]) for field in ("starts_at","expires_at"))
    if clock>=expiry:
        return _stop_or_retry(job,"SESSION_WINDOW_EXPIRED")
    if clock<start:
        return _stop_or_retry(job,"SESSION_NOT_OPEN",retry_after=int((start-clock).total_seconds()))
    account = db.one("SELECT enabled,write_authority FROM paper_account WHERE id=1")
    if not db.settings.launch_authority or not account or not account["enabled"] or not account["write_authority"]:
        return _stop_or_retry(job,"PAPER_PAUSED_OR_READ_ONLY")
    if listing_isin({"symbol":symbol})!=order["isin"]:
        return _stop_or_retry(job,"LISTING_IDENTITY_CHANGED")
    try:
        quote,fx,fx_record,_ = ledger.quote_eur(symbol)
    except SourceError as exc:
        return _stop_or_retry(job,"QUOTE_UNAVAILABLE",retry_after=exc.retry_after or 0)
    if quote.symbol!=symbol or quote.currency!="EUR" or quote.exchange_timezone!=order["exchange_timezone"]:
        return _stop_or_retry(job,"QUOTE_WRONG_LISTING")
    if str(quote.observed_at.astimezone(start.tzinfo).date())!=order["session_date"]:
        return _stop_or_retry(job,"QUOTE_EXPIRED")
    unit = quote.price*fx
    mark = dict(status="OBSERVED",quote=quote.document(),fx=fx_record,unit_eur=str(unit))
    with db.transaction() as conn:
        account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
        prior = conn.execute("SELECT payload FROM paper_event WHERE id=%s",(key,)).fetchone()
        if prior:
            return dict(status="EXECUTED",event_id=key,fill=prior["payload"])
        clock = now()
        if clock>=expiry:
            return _stop_or_retry(job,"SESSION_WINDOW_EXPIRED")
        problem = order_quote_reason(mark,clock)
        if problem:
            return _stop_or_retry(job,problem)
        if not account or not account["enabled"] or not account["write_authority"]:
            return _stop_or_retry(job,"PAPER_PAUSED_OR_READ_ONLY")
        latest = conn.execute("""SELECT id,snapshot FROM analysis WHERE symbol=%s AND as_of BETWEEN %s AND %s
            ORDER BY as_of DESC,created_at DESC LIMIT 1""",(symbol,clock-timedelta(days=7),clock)).fetchone()
        if not latest:
            return _stop_or_retry(job,"ANALYSIS_CHANGED_OR_UNAVAILABLE")
        snapshot = latest["snapshot"]
        if (listing_isin(snapshot)!=order["isin"] or snapshot.get("country") not in {None,order["country"]}
                or snapshot.get("exchange") not in {None,order["mic"]}
                or not snapshot_security(snapshot)["common_equity_model_allowed"]):
            return _stop_or_retry(job,"LISTING_IDENTITY_CHANGED")
        if not purchase_capacity_cents(snapshot,user_order=user_order):
            return _stop_or_retry(job,"PURCHASE_LIQUIDITY_UNVERIFIED")
        cap = number((snapshot.get("metrics") or {}).get("market_cap_eur"))
        sector = (snapshot.get("sector") or "").casefold()
        if not cap or not sector:
            return _stop_or_retry(job,"CLASSIFICATION_UNAVAILABLE")
        held = conn.execute("SELECT units,cost_cents,region,style FROM paper_lot WHERE symbol=%s ORDER BY id",(symbol,)).fetchall()
        held_units = sum(lot["units"] for lot in held)
        open_cost = sum(lot["cost_cents"] for lot in held) if target_position else 0
        order_cap = order["maximum_cents"]-open_cost
        minimum = order.get("minimum_cents",0)-open_cost
        if target_position and minimum<=0:
            return dict(status="TARGET_REACHED",open_cost_cents=open_cost)
        region = held[0]["region"] if held else region_of(order["country"])
        style = held[0]["style"] if held else "LARGE" if cap>=STRATEGIES["LARGE_DIP"]["min_cap_eur"] else "SMALL_MID"
        exposure = exposure_state(conn,account,clock,override_symbol=symbol,override_mark=mark)
        if exposure is None:
            return _stop_or_retry(job,"PORTFOLIO_MARKS_INCOMPLETE")
        capital = exposure["capital"]
        peak = conn.execute("""SELECT max((document->>'net_nav_cents')::bigint) AS peak
            FROM paper_nav WHERE document->>'complete'='true' AND at<=%s""",(clock,)).fetchone()["peak"]
        if capital<=max(peak or 0,account["initial_cents"])*(1-ACCOUNT_STOP):
            return _stop_or_retry(job,"ACCOUNT_RISK_STOP")
        macro = conn.execute("SELECT value FROM app_config WHERE key=%s",(MACRO_KEY,)).fetchone()
        regime = macro["value"] if macro else {}
        limit = number(regime.get("equity_cap")) if regime.get("status")=="FILTERED" else None
        macro_capacity = order_cap
        if not target_position and limit is not None and timedelta(0)<=clock-datetime.fromisoformat(regime["available_at"])<=timedelta(days=3):
            macro_capacity = int(capital*limit)-exposure["total"]
        # Leave room for execution costs to reduce the sector concentration denominator.
        sector_limit = Decimal(str(SECTOR_LIMIT))
        sector_capacity = int((sector_limit*capital-exposure["sectors"][sector])/(1+sector_limit*Decimal(".003")))
        risk_headroom = min(macro_capacity,sector_capacity,
                            entry_headroom(exposure,account,capital,symbol,region,style,held_units,
                                           directed_allocation=target_position))
        liquidity = remaining_purchase_capacity(conn,snapshot,clock,user_order=user_order)
        maximum = min(order_cap,risk_headroom,liquidity)
        if directed_units:
            units = requested_units
            _,gross,fee = trade_amount(unit,units,is_buy=True)
            if gross <= 0 or gross+fee > maximum:
                reason = "ORDER_BUDGET_LIMIT" if gross+fee>order["maximum_cents"] else (
                    "ORDER_VOLUME_PARTICIPATION_LIMIT" if gross+fee>liquidity else "CASH_OR_EXPOSURE_LIMIT")
                return _stop_or_retry(job,reason)
        else:
            units = affordable_buy_units(unit,MAX_ORDER_UNITS,maximum)
            _,gross,fee = trade_amount(unit,units,is_buy=True)
            if units==0 or gross<=0 or gross+fee<minimum or (not target_position and unit*units*100<MIN_PURCHASE_CENTS):
                reason = "ORDER_VOLUME_PARTICIPATION_LIMIT" if liquidity<minimum else (
                    "CASH_OR_EXPOSURE_LIMIT" if risk_headroom<minimum else "WHOLE_SHARE_MINIMUM")
                return _stop_or_retry(job,reason)
        plan = dict(symbol=symbol,mark=mark,region=region,style=style,action="OVERWEIGHT" if held else "BUY",
                    issuer=issuer_key(snapshot),analysis_id=latest["id"],current_units=held_units,
                    target_units=held_units+units,reasons=["USER_SCHEDULED_PAPER_BUY"])
        plan["analysis_id"] = str(plan["analysis_id"])
        fill,reason = managed_order(conn,account,key,plan,capital,order_cap,scheduled=order)
        if reason:
            return _stop_or_retry(job,reason)
        return dict(status="EXECUTED",event_id=key,fill=fill)
