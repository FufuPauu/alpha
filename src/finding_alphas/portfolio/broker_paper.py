"""Durable order and execution ledger for an explicitly configured paper account."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import json
import os
from pathlib import Path
import sqlite3


D = Decimal
SPREAD_MAX = D("0.0015")
SLIPPAGE_MAX = D("0.0010")
ADV_FRACTION = D("0.01")


def utc_now():
    return datetime.now(timezone.utc)


def decimal(value):
    result = D(str(value))
    if not result.is_finite():
        raise ValueError("Dato de ejecución no finito.")
    return result


def adaptive_price(side, bid, ask, tick, decision, *, previous=None):
    bid, ask, tick, decision = map(decimal, (bid, ask, tick, decision))
    if side not in {"BUY", "SELL"} or not 0 < bid <= ask or min(tick, decision) <= 0:
        return None
    midpoint = (bid+ask)/2
    if (ask-bid)/midpoint > SPREAD_MAX:
        return None
    cap = decision*(1+SLIPPAGE_MAX if side == "BUY" else 1-SLIPPAGE_MAX)
    if side == "BUY":
        raw = min(midpoint if previous is None else decimal(previous)+tick, ask, cap)
        limit = (raw/tick).to_integral_value(rounding=ROUND_FLOOR)*tick
        return limit if limit >= bid and (previous is None or limit > decimal(previous)) else None
    raw = max(midpoint if previous is None else decimal(previous)-tick, bid, cap)
    limit = (raw/tick).to_integral_value(rounding=ROUND_CEILING)*tick
    return limit if limit <= ask and (previous is None or limit < decimal(previous)) else None


def shortfall(side, quantity, decision, price, decision_fx, fill_fx, commission, commission_fx):
    sign = 1 if side == "BUY" else -1
    quantity, decision, price = map(decimal, (quantity, decision, price))
    result = dict(price_shortfall_local=str(sign*quantity*(price-decision)),
                  decision_notional_local=str(quantity*decision))
    if decision_fx is None or fill_fx is None or commission is None or commission_fx is None:
        return result | dict(status="PARTIAL_ATTRIBUTION")
    decision_fx, fill_fx, commission, commission_fx = map(decimal, (decision_fx, fill_fx, commission, commission_fx))
    slippage = sign*quantity*(price-decision)*decision_fx
    fx = sign*quantity*price*(fill_fx-decision_fx)
    fee = commission*commission_fx
    return result | dict(status="COMPLETE", slippage_eur=str(slippage), execution_fx_eur=str(fx),
                         commission_eur=str(fee), shortfall_eur=str(slippage+fx+fee))


class PaperStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as conn:
            conn.executescript("""CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS intent(ref TEXT PRIMARY KEY, document TEXT NOT NULL, state TEXT NOT NULL,
                    limit_price TEXT NOT NULL, changed_at TEXT NOT NULL, session TEXT NOT NULL, repriced INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS fill(id TEXT PRIMARY KEY, ref TEXT NOT NULL REFERENCES intent(ref),
                    at TEXT NOT NULL, document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS decision(ref TEXT PRIMARY KEY, at TEXT NOT NULL, session TEXT NOT NULL,
                    document TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(session TEXT PRIMARY KEY, document TEXT NOT NULL);""")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    @contextmanager
    def writer(self):
        # The OS releases this lock after a crash. Do not delete the lock file.
        with self.path.with_suffix(self.path.suffix+".lock").open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def bind(self, account):
        with self.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO setting VALUES('account',?)", (account,))
            if conn.execute("SELECT value FROM setting WHERE key='account'").fetchone()[0] != account:
                raise ValueError("El libro pertenece a otra cuenta.")

    def setting(self, key):
        with self.transaction() as conn:
            row = conn.execute("SELECT value FROM setting WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def save_setting(self, key, value):
        with self.transaction() as conn:
            conn.execute("INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key,json.dumps(value, allow_nan=False)))

    def observations(self, session, proposals):
        with self.transaction() as conn:
            conn.executemany("INSERT OR IGNORE INTO decision VALUES(?,?,?,?)",
                [(p["ref"],p["decided_at"],session,json.dumps(p, allow_nan=False)) for p in proposals])

    def theoretical_book(self, session):
        baseline = self.setting("baseline")
        if baseline is None:
            return None
        holdings = {}
        cash = decimal(baseline["nav_eur"])
        with self.transaction() as conn:
            decisions = [json.loads(row[0]) for row in conn.execute("SELECT document FROM decision WHERE session<=? ORDER BY at,ref", (session,))]
        for p in decisions:
            if p.get("document_veto") or p.get("earnings_block"):
                if p["target_units"] > holdings.get(p["conid"],0):
                    continue
            if p.get("decision_fx") is None:
                return None
            cash -= (p["target_units"]-holdings.get(p["conid"],0))*decimal(p["decision_price"])*decimal(p["decision_fx"])
            holdings[p["conid"]] = p["target_units"]
        return cash, {k:v for k,v in holdings.items() if v}

    def audit_exists(self, session):
        with self.transaction() as conn:
            row = conn.execute("SELECT document FROM audit WHERE session=?",(session,)).fetchone()
        if not row:
            return False
        report = json.loads(row[0])
        return report["simulated_nav_eur"] is not None and report["theoretical_nav_eur"] is not None and report["shortfall_eur"] is not None

    def working(self):
        with self.transaction() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM intent WHERE state IN ('SENDING','WORKING','CANCELLING')")]

    def add_intent(self, ref, intent, price, clock, session):
        with self.transaction() as conn:
            return bool(conn.execute("INSERT OR IGNORE INTO intent VALUES(?,?,'SENDING',?,?,?,0)",
                (ref, json.dumps(intent, allow_nan=False), str(price), clock.isoformat(), session)).rowcount)

    def set_state(self, ref, state, clock, *, price=None):
        with self.transaction() as conn:
            if price is None:
                conn.execute("UPDATE intent SET state=?,changed_at=? WHERE ref=?", (state,clock.isoformat(),ref))
            else:
                conn.execute("UPDATE intent SET state=?,changed_at=?,limit_price=?,repriced=1 WHERE ref=?",
                    (state,clock.isoformat(),str(price),ref))

    def record_fills(self, fills):
        with self.transaction() as conn:
            for fill in fills:
                intent = conn.execute("SELECT document FROM intent WHERE ref=?", (fill["ref"],)).fetchone()
                if intent is None:
                    continue
                original = json.loads(intent[0])
                if (original["conid"] != fill["conid"] or original["side"] != fill["side"]
                        or decimal(fill["quantity"]) <= 0 or decimal(fill["price"]) <= 0):
                    raise ValueError("Fill incompatible con la orden registrada.")
                existing = conn.execute("SELECT document FROM fill WHERE id=?", (fill["id"],)).fetchone()
                old = json.loads(existing[0]) if existing else {}
                late = dict(fill)
                if old:
                    for key in ("fill_fx", "commission", "commission_currency", "commission_fx"):
                        if late.get(key) is None:
                            late[key] = old.get(key)
                report = late | shortfall(original["side"], late["quantity"], original["decision_price"], late["price"],
                    original.get("decision_fx"), late.get("fill_fx"), late.get("commission"), late.get("commission_fx"))
                conn.execute("""INSERT INTO fill VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document""",
                    (fill["id"], fill["ref"], fill["at"], json.dumps(report, allow_nan=False)))

    def positions(self):
        units = {}
        with self.transaction() as conn:
            for row in conn.execute("SELECT document FROM fill"):
                fill = json.loads(row[0])
                key, qty = fill["conid"], decimal(fill["quantity"])
                units[key] = units.get(key, D(0)) + (qty if fill["side"] == "BUY" else -qty)
        return {key: value for key, value in units.items() if value}

    def participation(self, session, conid):
        with self.transaction() as conn:
            rows = conn.execute("""SELECT i.document, f.document AS filled, i.state FROM intent i
                LEFT JOIN fill f ON i.ref=f.ref WHERE i.session=?""", (session,)).fetchall()
        return sum((decimal(json.loads(row["filled"])["quantity"]) for row in rows
                    if row["filled"] and json.loads(row["document"])["conid"] == conid), D(0))

    def filled_units(self, ref):
        with self.transaction() as conn:
            return sum((decimal(json.loads(r[0])["quantity"]) for r in conn.execute("SELECT document FROM fill WHERE ref=?",(ref,))), D(0))

    def write_audit(self, session, close, nav, *, theoretical_nav=None):
        with self.transaction() as conn:
            intents = [json.loads(r[0]) for r in conn.execute("SELECT document FROM intent WHERE session=?", (session,))]
            fills = [json.loads(r[0]) for r in conn.execute("""SELECT f.document FROM fill f JOIN intent i USING(ref)
                      WHERE i.session=?""", (session,))]
            previous = conn.execute("SELECT document FROM audit WHERE session<? ORDER BY session DESC LIMIT 1", (session,)).fetchone()
            previous = json.loads(previous[0]) if previous else {}
            attribution = {}
            for key in ("slippage_eur", "execution_fx_eur", "commission_eur", "shortfall_eur"):
                known = [decimal(fill[key]) for fill in fills if fill.get(key) is not None]
                attribution[key] = str(sum(known, D(0))) if len(known) == len(fills) else None
            local_slippage, broker_fees = {}, {}
            for fill in fills:
                currency = fill.get("currency") or "UNKNOWN"
                local_slippage[currency] = local_slippage.get(currency,D(0))+decimal(fill["price_shortfall_local"])
                if fill.get("commission") is not None and fill.get("commission_currency"):
                    currency = fill["commission_currency"]
                    broker_fees[currency] = broker_fees.get(currency,D(0))+decimal(fill["commission"])
            benchmark = decimal(theoretical_nav) if theoretical_nav is not None else None
            venue = decimal(nav) if nav is not None else None
            def performance(current, key):
                prior = decimal(previous[key]) if previous.get(key) else None
                return str(current/prior-1) if current is not None and prior and prior > 0 else None

            report = dict(session=session, close=close.isoformat(), simulated_nav_eur=str(venue) if venue is not None else None,
                theoretical_nav_eur=str(benchmark) if benchmark is not None else None,
                simulated_return=performance(venue,"simulated_nav_eur"),
                theoretical_return=performance(benchmark,"theoretical_nav_eur"),
                cash_flows_reconciled=False, order_intents=len(intents), fills=len(fills),
                executed_units=str(sum((decimal(f["quantity"]) for f in fills), D(0))),
                requested_units=str(sum((decimal(i["quantity"]) for i in intents), D(0))),
                status="OBSERVED" if venue is not None else "NAV_UNAVAILABLE",
                slippage_by_currency={k:str(v) for k,v in local_slippage.items()},
                reported_fees_by_currency={k:str(v) for k,v in broker_fees.items()},
                pending_fee_reports=sum(fill.get("commission") is None for fill in fills),
                price_and_fx_basis="IBKR paper fills; FX converted only when an evidence-based rate is available", **attribution)
            conn.execute("INSERT INTO audit VALUES(?,?) ON CONFLICT(session) DO UPDATE SET document=excluded.document",
                         (session, json.dumps(report, allow_nan=False)))
            return report


def broker_cycle(broker, store, proposals, *, session, clock, allow_orders, manage_orders=True, halt_buys=False):
    """Reconcile first. A submitted but unconfirmed intent blocks duplicate orders."""
    store.record_fills(broker.executions())
    remote = broker.positions()
    local = store.positions()
    open_orders, terminal = broker.order_state()
    working = store.working()
    refs = {row["ref"] for row in working}
    if remote != local or set(open_orders)-refs or any(ref not in open_orders and ref not in terminal for ref in refs):
        return dict(status="RECONCILIATION_BLOCKED", local={k:str(v) for k,v in local.items()},
                    remote={k:str(v) for k,v in remote.items()})
    for row in working:
        ref = row["ref"]
        intent = json.loads(row["document"])
        if ref in terminal:
            if terminal[ref] == "FILLED" and store.filled_units(ref) != intent["quantity"]:
                return dict(status="RECONCILIATION_BLOCKED", reason="FILL_REPORT_PENDING")
            store.set_state(ref, terminal[ref], clock)
            continue
        if not manage_orders:
            continue
        elapsed = (clock-datetime.fromisoformat(row["changed_at"])).total_seconds()
        if row["state"] == "CANCELLING":
            if elapsed >= 30:
                store.set_state(ref,"CANCELLING",clock)
                broker.cancel(ref)
            continue
        if (not allow_orders or (halt_buys and intent["side"] == "BUY")
                or row["session"] != session or datetime.fromisoformat(intent["expires_at"]) <= clock
                or (clock-datetime.fromisoformat(intent["submitted_at"])).total_seconds() >= 120):
            store.set_state(ref, "CANCELLING", clock)
            broker.cancel(ref)
        elif not row["repriced"] and elapsed >= 60:
            try:
                bid, ask, tick = broker.book(intent["conid"])
                price = adaptive_price(intent["side"],bid,ask,tick,intent["decision_price"],previous=row["limit_price"])
            except (ValueError, TimeoutError):
                price = None
            if price is None:
                store.set_state(ref,"CANCELLING",clock)
                broker.cancel(ref)
            else:
                store.set_state(ref, "WORKING", clock, price=price)
                broker.replace(ref, price)
    if not allow_orders or not proposals:
        return dict(status="RECONCILED", open_orders=len(open_orders))
    store.observations(session, proposals)
    if open_orders:
        return dict(status="RECONCILED", open_orders=len(open_orders))
    for original in proposals:
        intent = dict(original)
        expires = datetime.fromisoformat(intent["expires_at"])
        decided = datetime.fromisoformat(intent["decided_at"])
        if not decided <= clock < expires <= decided+timedelta(minutes=15):
            continue
        held = int(local.get(intent["conid"],0))
        delta = intent["target_units"]-held
        if not isinstance(delta, int) or (delta < 0 and abs(delta) > held) or not delta:
            continue
        action = intent.get("action")
        if ((action in {"BUY", "OVERWEIGHT"} and delta < 0)
                or (action in {"TRIM", "EXIT", "FREE_CALL", "RISK_REDUCTION"} and delta > 0)):
            continue
        if delta > 0 and (halt_buys or intent.get("document_veto") or (held == 0 and intent.get("earnings_block"))):
            continue
        if not broker.session_open(intent["conid"], clock):
            continue
        adv = decimal(broker.adv20(intent["conid"], session))
        participation = store.participation(session, intent["conid"])
        if adv <= 0 or abs(delta)+participation > ADV_FRACTION*adv:
            continue
        intent.update(side="BUY" if delta > 0 else "SELL", quantity=abs(delta), submitted_at=clock.isoformat())
        bid, ask, tick = broker.book(intent["conid"])
        price = adaptive_price(intent["side"],bid,ask,tick,intent["decision_price"])
        if price is None:
            continue
        if not store.add_intent(intent["ref"], intent, price, clock, session):
            continue
        broker.submit(intent, price)
        store.set_state(intent["ref"],"WORKING",clock)
        return dict(status="PAPER_LIMIT_SUBMITTED", reference=intent["ref"])
    return dict(status="RECONCILED", open_orders=0)
