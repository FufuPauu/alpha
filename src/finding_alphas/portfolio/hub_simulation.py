'''Forward-only model portfolio. No order tickets or writes to the settlement ledger.'''
from datetime import datetime, timedelta
from math import prod

from ..db import Jsonb
from ..research.hub_committee import COST, H, positive_ev, review_metrics

KEY = "hub_forward_book"
CONTROL = "hub_autonomy"
MAX_NAMES = 9


def empty_book(cents):
    return dict(initial=cents, cash=cents, nav=cents, pending={}, positions={}, events=[], history=[])


def screen(snapshot):
    '''Research hypothesis only. Price/return units cancel within each listing.'''
    from ..research.valuation import ModelInputs
    defaults = [vars(ModelInputs())]
    if snapshot.get("version") in {"research-3.4-hub","research-3.4.1-hub","research-3.5-hub","research-3.6-hub"}:
        defaults.append(vars(ModelInputs(discount_mode="AUTO")))
    if snapshot.get("hub_parameters") not in defaults:
        return "Escenario personalizado fuera del mandato"
    if snapshot.get("version") in {"research-3.4-hub","research-3.4.1-hub","research-3.5-hub","research-3.6-hub"}:
        if snapshot["company"].get("book_equity_proxy"):
            return "Pendiente de conciliar patrimonio ordinario"
        thesis = snapshot["thesis"]
        if thesis["combined_upside"]<=0:
            return "Valoración conjunta sin margen"
        if not snapshot["macro"]["curve"] or thesis["anchor_price"] is None:
            return "Referencia de tipos insuficiente"
        if min(thesis["anchor_price"],thesis["stress_price"] or 0)<=float(snapshot["quote"]["price"]):
            return "Sin margen bajo estrés de descuento"
    if not positive_ev(snapshot):
        return "Potencial o EV bajo estrés insuficiente"
    if not snapshot.get("isin") or not snapshot.get("fx"):
        return "Falta ISIN o cambio del cierre"
    if snapshot["company"].get("trimmed_statements"):
        return "Estados recortados"
    if (snapshot["metrics"].get("daily_turnover_eur") or 0) < 500_000:
        return "Liquidez insuficiente"
    if snapshot["information_audit"].get("blocking"):
        return "Incidencias de integridad"
    if not {"qlib","kronos","tsfm"}.issubset(snapshot["external_engines"]["completed"]):
        return "Motores de precios incompletos"
    return None


def advance(book, snapshots, stamp):
    '''Reserve after review, enter at a later observed close, track split-adjusted price returns.'''
    day = stamp.date().isoformat()
    ordered = sorted(snapshots, key=lambda s:s["as_of"])
    latest = {s["isin"]:s for s in ordered if s.get("isin")}
    events = book["events"]
    held, pending = book["positions"], book["pending"]
    closed = {e["isin"] for e in events if e["action"]=="EXIT" and e.get("review_day")==day}
    for isin, lot in list(held.items()):
        s = latest.get(isin)
        if not s or not s["fx"] or s["company"]["listing_id"] != lot["listing"]:
            continue
        trace = s["filter_trace"]
        if lot["entry"] not in trace["dates"] or trace["dates"][-1] <= lot["day"]:
            continue
        points = [p for p in trace["raw_points"] if p["date"] > lot["entry"]]
        change = prod(1+p["value"] for p in points) * float(s["fx"]["eur_per_unit"])/lot["fx"]
        lot.update(day=trace["dates"][-1], sessions=len(points), value=round(lot["invested"]*change),
                   mark_id=s["id"])
        if len(points)>=H or change<=.80:
            proceeds = round(lot["value"]*(1-COST/2))
            book["cash"] += proceeds
            events.append(dict(action="EXIT",isin=isin,review_day=day,symbol=lot["symbol"],day=lot["day"],cents=proceeds,id=s["id"]))
            del held[isin]
            closed.add(isin)
    book["unpriced"] = [p["symbol"] for p in held.values()
                        if (stamp.date()-datetime.fromisoformat(p["day"]).date()).days>5]
    for isin, order in list(pending.items()):
        if day > order["expires"]:
            del pending[isin]
            continue
        s = latest.get(isin)
        if not s or not s["fx"] or s["company"]["listing_id"]!=order["listing"]:
            continue
        close = s["filter_trace"]["dates"][-1]
        if close <= order["signal"] or book["unpriced"]:
            continue
        del pending[isin]
        blocker = screen(s)
        if blocker:
            events.append(dict(action="CANCEL",symbol=order["symbol"],isin=isin,day=close,
                               cents=0,id=s["id"],reason=blocker))
            closed.add(isin)
            continue
        spent = order["budget"]
        if spent > book["cash"]:
            continue
        book["cash"] -= spent
        invested = round(spent*(1-COST/2))
        held[isin] = dict(symbol=order["symbol"],listing=order["listing"],entry=close,day=close,
                          fx=float(s["fx"]["eur_per_unit"]),sessions=0,cost=spent,invested=invested,
                          value=invested,signal_id=order["id"],mark_id=s["id"])
        events.append(dict(action="ENTRY",symbol=order["symbol"],day=close,cents=spent,id=s["id"]))
    nav = book["cash"] + sum(p["value"] for p in held.values())
    book["nav"] = nav
    ranked = sorted(latest.values(),key=lambda s:(-s["pre_delivery_audit"]["agent_synthesis"]["conservative_ev"],s["symbol"]))
    for s in ranked:
        if book["unpriced"] or len(held)+len(pending)>=MAX_NAMES:
            break
        isin = s["isin"]
        if isin in held or isin in pending or isin in closed or screen(s):
            continue
        # At most 10% per name and 1% NAV loss at the historical worst-decile mean.
        tail = max(.10,-review_metrics(s)["worst_decile_mean_net_return"])
        free = book["cash"]-sum(p["budget"] for p in pending.values())-round(.10*nav)
        budget = min(free,int(nav*.01/tail))
        if budget>=100:
            pending[isin] = dict(symbol=s["symbol"],listing=s["company"]["listing_id"],budget=budget,
                                 signal=day,expires=(stamp+timedelta(days=7)).date().isoformat(),id=s["id"])
    if not book["unpriced"]:
        if book["history"] and book["history"][-1]["day"]==day:
            book["history"].pop()
        book["history"].append(dict(day=day,nav=nav))
    book.update(history=book["history"][-756:],events=events[-200:],updated_at=stamp.isoformat())
    return book


def update_book(conn, snapshots, stamp, plans, fx_histories):
    from .hub_adaptive import rebalance
    from ..research.hub_online import learn
    account = conn.execute("SELECT initial_cents,managed,write_authority FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
    if not account or not account["managed"] or not account["write_authority"]:
        return None
    control = conn.execute("SELECT value FROM app_config WHERE key=%s",(CONTROL,)).fetchone()
    if control and not control["value"]["active"]:
        return None
    saved = conn.execute("SELECT value FROM app_config WHERE key=%s",(KEY,)).fetchone()
    book = saved["value"] if saved else empty_book(account["initial_cents"])
    learners = {s["id"]:learn(conn,s) for s in sorted(snapshots,key=lambda x:x["as_of"]) if s.get("isin")}
    details = rebalance(book,snapshots,learners,stamp,fx_histories)
    for plan in plans:
        d = details[plan["analysis_id"]]
        plan.update(d)
        plan["recommendation"] = d["action"]
    conn.execute('''INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
        DO UPDATE SET value=excluded.value,updated_at=now()''',(KEY,Jsonb(book)))
    return dict(nav=book["nav"],pending=len(book["pending"]),positions=len(book["positions"]),
                policy=book["policy"],optimizer=book["optimizer"])
