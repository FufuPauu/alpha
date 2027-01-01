'''Lightweight MCP marks and learning, independent of large-model availability.'''
from datetime import date, datetime
from hashlib import sha256
from math import isfinite

from ..db import Jsonb, now
from ..research.financial_hub_pipeline import capture_daily_history, capture_tool_call, persist_capture, verify_capture, causal_noise_filter
from ..research.hub_committee import price_models
from ..research.hub_fx import collect_fx, reference_fx
from ..research.hub_inputs import ISIN, decode, resolve_equity, require
from ..research.hub_online import learn
from ..research.service import RESEARCH_VERSION, canonical
from ..research.valuation import ModelInputs
from .hub_simulation import CONTROL, KEY
from .hub_mandate import deployment
from .hub_adaptive import POLICY, settle


def daily_view(data,listing,day):
    require(data["listingId"]==listing and data["adjustment"]=="split_adjusted"
            and data["resolution"]=="1d" and not data.get("truncated"),"Histórico de seguimiento incompatible")
    dates,prices = data["bars"]["t"],data["bars"]["c"]
    require(len(dates)==len(prices) and dates==sorted(set(dates)),"Cierres desalineados")
    prior = None
    points = []
    for stamp,price in zip(dates,prices):
        when = date.fromisoformat(stamp)
        require(when<=day,"Barra futura")
        if when==day:
            continue
        require(type(price) in (float,int) and isfinite(price) and price>0,"Precio inválido")
        if prior:
            require(0<(when-prior[0]).days<=10,"Histórico discontinuo")
            points.append(dict(date=stamp,value=price/prior[1]-1))
        prior = when,price
    require(len(points)>=756 and (day-prior[0]).days<6,"Cobertura temporal insuficiente")
    return causal_noise_filter(points,window=31)


def reference(db,identifier,partial):
    if partial:
        row = db.one("""SELECT result FROM job WHERE id=%s AND kind='research' AND state='DONE'
                        AND result->>'status'='PRICE_ONLY' """,(identifier,))
        require(row is not None,"Estudio parcial ausente")
        report = row["result"]
        # Rebuild identity from archived MCP evidence, never from a job label.
        profile,identity,quote,_,_,trace = decode(report["captures"],report["symbol"],
            datetime.fromisoformat(report["as_of"]),modern=True,allow_partial=True,sector_models=True)
        require(ISIN.fullmatch(identity.get("isin") or ""),"ISIN no disponible para aprendizaje")
        return dict(id=str(identifier),isin=identity["isin"],reporting_currency=quote.currency,
                    company=profile,symbol=report["symbol"],filter_trace=trace)
    row = db.one("SELECT snapshot,snapshot_hash FROM analysis WHERE id=%s",(identifier,))
    if not row:
        raise ValueError("Análisis de referencia ausente")
    source = row["snapshot"]
    if sha256(canonical(source).encode()).hexdigest()!=row["snapshot_hash"]:
        raise ValueError("Análisis de referencia modificado")
    from ..research.math_approval import review_snapshot
    if not review_snapshot(source)["delivery_allowed"]:
        raise ValueError("Análisis de referencia sin aprobación matemática")
    return source


def monitor(services,identifier,*,partial=False):
    db = services.db
    source = reference(db,identifier,partial)
    isin = source["isin"]
    listing = source["company"]["listing_id"]
    currency = source["reporting_currency"]
    folder = db.settings.storage/"financial-hub"
    client = services.financial_hub_mcp
    refs = []
    def archive(packet,dataset):
        ref = persist_capture(folder,packet)
        refs.append(ref)
        content = packet["raw_result"]["structuredContent"]
        require(verify_capture(ref) and content["dataset"]==dataset,"Paquete de seguimiento no verificable")
        return content["data"]
    resolved = archive(capture_tool_call(client,"search",dict(mode="resolve",params={"identifiers":[{"kind":"isin","value":isin}]})),"search.resolve")
    security = resolve_equity(resolved["data"],isin)
    require(security["listingId"]==listing and security["currency"]==currency
            and security["instrumentId"]==source["company"]["instrument_id"],"Cambio de identidad o moneda")
    chart = archive(capture_daily_history(client, listing), "get_prices.bars")
    view = daily_view(chart,listing,now().date())
    close = view["dates"][-1]
    require(close>=source["filter_trace"]["dates"][-1],"Cierre anterior al informe")
    _,vote = price_models(view)
    fx_refs = [] if partial else collect_fx(client,folder,currency)
    fx = None if partial else reference_fx(fx_refs,currency,close,now())
    fresh = dict(id=source["id"],company=source["company"],isin=isin,reporting_currency=currency,
                 filter_trace=view,fx=fx,pre_delivery_audit=dict(agent_synthesis=vote))
    with db.transaction() as conn:
        account = conn.execute("SELECT managed,write_authority FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
        control = conn.execute("SELECT value FROM app_config WHERE key=%s",(CONTROL,)).fetchone()
        if (not db.settings.launch_authority or not account or not account["managed"] or not account["write_authority"]
                or control and not control["value"]["active"]):
            return dict(status="PAUSED")
        saved = conn.execute("SELECT value FROM app_config WHERE key=%s",(KEY,)).fetchone()
        changed = False
        stats = learn(conn,fresh)
        from ..research.hub_challengers import VERSION, forward
        key = f"hub_trial:{VERSION}:{listing}:{isin}:{currency}"
        trial = conn.execute("SELECT value FROM app_config WHERE key=%s",(key,)).fetchone()
        prior = trial["value"] if trial else None
        try:
            updated = forward(view,prior,now())
        except (ValueError,ArithmeticError) as exc:
            # A failed shadow fit cannot block marks or simulated settlement.
            import logging
            logging.getLogger(__name__).warning("Prueba omitida para %s: %s",listing,exc)
        else:
            if updated is not prior:
                conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                    DO UPDATE SET value=excluded.value,updated_at=now()""",(key,Jsonb(updated)))
        if not partial and close > source["filter_trace"]["dates"][-1]:
            current = conn.execute("""SELECT 1 FROM analysis WHERE symbol=%s AND snapshot->>'version'=%s
                AND snapshot #>> '{company,listing_id}'=%s AND snapshot #>> '{filter_trace,dates,-1}'>=%s
                AND snapshot->'hub_parameters'=%s LIMIT 1""",
                (source["symbol"],RESEARCH_VERSION,str(listing),close,Jsonb(vars(ModelInputs(discount_mode="AUTO"))))).fetchone()
            if not current:
                services.queue.enqueue("research",dict(symbol=source["symbol"],automatic=True),
                    f"hub-close-review:{listing}:{close}:{RESEARCH_VERSION}",priority=7,connection=conn)
        if not partial and saved and saved["value"].get("policy")==POLICY and fx and stats["through"]==close:
            book = saved["value"]
            stamp = now()
            day = stamp.date().isoformat()
            held = book["positions"].get(isin)
            changed = bool((held and held["day"]<close) or
                           (isin in book["pending"] and book["pending"][isin]["signal"]<close))
            settle(book,{isin:fresh},day)
            book["unpriced"] = [p["symbol"] for p in book["positions"].values()
                                if (stamp.date()-date.fromisoformat(p["day"])).days>5]
            if not book["unpriced"]:
                if book["history"] and book["history"][-1]["day"]==day:
                    book["history"].pop()
                book["history"].append(dict(day=day,nav=book["nav"]))
            book.update(updated_at=stamp.isoformat(),deployment=deployment(book,day))
            conn.execute("UPDATE app_config SET value=%s,updated_at=now() WHERE key=%s",(Jsonb(book),KEY))
        record = dict(analysis_id=source["id"],price_only=partial,isin=isin,listing=listing,close=close,fx=fx,
                      captures=refs+fx_refs,learning=stats,observed_at=now().isoformat())
        conn.execute('''INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING''',
                     (f"hub_observed:{listing}:{close}:"+("fx" if fx else "local"),Jsonb(record)))
    status = "TRAINED_ONLY" if partial else "MARKED" if fx else "NO_FX"
    return dict(changed=changed,status=status,close=close,examples=stats["examples"],symbol=source["symbol"])
