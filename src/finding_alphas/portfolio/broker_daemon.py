"""Run the independent IBKR paper trial using recent manager decisions."""
from datetime import timedelta
from hashlib import sha256
import json
import logging
import os
import re
from pathlib import Path

from finding_alphas.market_data.models import symbol_key
from .broker_paper import D, PaperStore, broker_cycle, decimal, utc_now
from .event_risk import earnings_block


log = logging.getLogger(__name__)


def manager_proposals(db, contracts, clock):
    from finding_alphas.research.document_signals import document_veto
    with db.transaction() as conn:
        run = conn.execute("SELECT id,at FROM manager_run WHERE at<=%s ORDER BY at DESC,id DESC LIMIT 1",(clock,)).fetchone()
        if not run or clock-run["at"] >= timedelta(minutes=12):
            return []
        rows = conn.execute("""SELECT d.symbol,d.document,a.snapshot FROM manager_decision d
            LEFT JOIN LATERAL (SELECT snapshot FROM analysis WHERE symbol=d.symbol AND as_of<=%s
                ORDER BY as_of DESC,created_at DESC LIMIT 1) a ON true WHERE d.run_id=%s AND d.symbol=ANY(%s)""",
            (clock,run["id"],list(contracts))).fetchall()
        proposals = []
        for row in rows:
            plan, snapshot = row["document"], row["snapshot"]
            mark = plan.get("mark") or {}
            quote = (mark.get("quote") or {})
            target = plan.get("target_units")
            if (not snapshot or plan.get("action") not in {"BUY","OVERWEIGHT","TRIM","EXIT","FREE_CALL"}
                    or not quote.get("price") or type(target) is not int or target < 0):
                continue
            if plan["action"] in {"BUY","OVERWEIGHT"} and str(snapshot["id"]) != str(plan.get("analysis_id")):
                continue
            conid = contracts[row["symbol"]]
            ref = "FA"+sha256(f"{run['id']}:{conid}".encode()).hexdigest()[:25]
            fx = decimal(mark["unit_eur"])/decimal(quote["price"])
            proposals.append(dict(ref=ref, conid=conid, symbol=row["symbol"], target_units=target,
                currency=quote["currency"], decision_price=str(decimal(quote["price"])), decision_fx=str(fx),
                decided_at=run["at"].isoformat(), expires_at=(run["at"]+timedelta(minutes=12)).isoformat(),
                document_veto=document_veto(conn,snapshot,clock), earnings_block=earnings_block(snapshot,clock),
                action=plan["action"]))
    return sorted(proposals,key=lambda p:(p["action"] in {"BUY","OVERWEIGHT"},p["symbol"]))


def broker_breaker(broker, store, *, day, clock, nav):
    guard = store.setting("risk") or {}
    if guard.get("session") != day:
        guard = dict(session=day, peak=str(nav), targets=None)
    peak = max(decimal(guard["peak"]), nav)
    guard["peak"] = str(peak)
    if peak > 0 and nav/peak-1 <= D("-.03") and guard["targets"] is None:
        guard["targets"] = {str(conid): int(units)//2 for conid,units in store.positions().items() if units>0}
    store.save_setting("risk", guard)
    if guard["targets"] is None:
        return None
    proposals = []
    for conid, holding in store.positions().items():
        target = guard["targets"].get(str(conid), 0)
        if holding <= target:
            continue
        bid, ask, _ = broker.book(conid)
        details = broker.contract(conid).contract
        price, fx = (bid+ask)/2, broker.fx(details.currency, clock)
        ref = "FR"+sha256(f"{day}:{conid}:{int(clock.timestamp())//180}".encode()).hexdigest()[:25]
        proposals.append(dict(ref=ref, conid=conid, symbol=details.symbol, target_units=target,
            currency=details.currency, decision_price=str(price), decision_fx=str(fx) if fx else None,
            decided_at=clock.isoformat(), expires_at=(clock+timedelta(minutes=3)).isoformat(), action="RISK_REDUCTION"))
    return proposals


def run_paper_broker(db, stop, *, state, contracts_file, calendar_name, port, client_id, allow_orders, once=False):
    import exchange_calendars as calendars
    from finding_alphas.adapters.ibkr_paper import IBKRPaper

    account = os.getenv("ALPHAS_IBKR_PAPER_ACCOUNT", "")
    if not re.fullmatch(r"DU\d+",account):
        raise SystemExit("Configura ALPHAS_IBKR_PAPER_ACCOUNT con la cuenta DU simulada.")
    contracts = {symbol_key(k):v for k,v in json.loads(Path(contracts_file).read_text(encoding="utf-8")).items()}
    if not contracts or any(type(x) is not int or x <= 0 for x in contracts.values()) or len(set(contracts.values()))!=len(contracts):
        raise ValueError("Se requiere una correspondencia única entre símbolos y conId de IBKR.")
    calendar = calendars.get_calendar(calendar_name)
    store = PaperStore(state)
    broker = IBKRPaper(account=account,port=port,client_id=client_id,read_only=not allow_orders)
    with store.writer():
        store.bind(account)
        try:
            while not stop.is_set():
                clock = utc_now()
                result = None
                try:
                    broker.connect()
                    exchange_day = str(clock.astimezone(calendar.tz).date())
                    scheduled = calendar.is_session(exchange_day)
                    start = calendar.session_open(exchange_day).to_pydatetime() if scheduled else None
                    close = calendar.session_close(exchange_day).to_pydatetime() if scheduled else None
                    in_session = bool(scheduled and start+timedelta(minutes=1) <= clock < close)
                    nav = broker.nav()
                    if nav is not None and not store.setting("baseline") and not broker.positions():
                        store.save_setting("baseline", dict(nav_eur=str(nav), at=clock.isoformat()))
                    proposals = []
                    reduce = None
                    enabled = allow_orders and in_session and nav is not None and nav > 0
                    if enabled:
                        reduce = broker_breaker(broker,store,day=exchange_day,clock=clock,nav=nav)
                        proposals = manager_proposals(db,contracts,clock) if reduce is None else reduce
                    result = broker_cycle(broker,store,proposals,session=exchange_day,clock=clock,allow_orders=enabled,
                        manage_orders=allow_orders,halt_buys=reduce is not None)
                    if scheduled and close+timedelta(minutes=5) <= clock <= close+timedelta(minutes=30) and not store.audit_exists(exchange_day):
                        if not result["status"].startswith("RECONCILIATION"):
                            book = store.theoretical_book(exchange_day)
                            theoretical = None
                            if book is not None:
                                cash, holdings = book
                                values = {i:broker.close_mark(i,close,exchange_day) for i in holdings}
                                if None not in values.values():
                                    theoretical = cash+sum((values[i]*units for i,units in holdings.items()), D(0))
                            report = store.write_audit(exchange_day,close,nav,theoretical_nav=theoretical)
                            output = Path(state).with_suffix(f".{exchange_day}.json")
                            temporary = output.with_suffix(".tmp")
                            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2),encoding="utf-8")
                            temporary.replace(output)
                    store.save_setting("health", dict(at=clock.isoformat(), **result))
                    if once:
                        return result
                    broker.ib.sleep(10 if store.working() else 30)
                except Exception as exc:
                    broker.ib.disconnect()
                    result = dict(status="BROKER_API_BLOCKED", reason=type(exc).__name__)
                    store.save_setting("health", dict(at=clock.isoformat(), **result))
                    log.warning("Ciclo IBKR suspendido por %s", type(exc).__name__)
                    if once:
                        return result
                    stop.wait(30)
        finally:
            broker.ib.disconnect()
