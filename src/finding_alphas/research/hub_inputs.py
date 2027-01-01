"""Collect first. Decode and validate the archived packets in a separate pass."""
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
import json
import re

from ..adapters.financial_hub_mcp import DEFAULT_ENDPOINT, FinancialHubMCPError
from ..market_data.models import Quote, decimal, symbol_key
from .financial_hub_mapper import STATEMENTS, map_annual_statements
from .financial_hub_pipeline import capture_daily_history, capture_tool_call, persist_capture, verify_capture, causal_noise_filter


class InsufficientHistory(ValueError):
    """A valid listing has too few regular observations to run the models."""


def require(ok, message):
    if not ok:
        raise ValueError("Financial Hub MCP: " + message)


ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def research_identifier(item):
    """Preserve the listing on providers whose ticker is unsafe for local paths."""
    mic = item.get("mic") or ""
    suffix = "."+mic if re.fullmatch(r"X[A-Z0-9]{3}",mic) else ""
    symbol = item.get("symbol")
    if isinstance(symbol,str) and symbol:
        try:
            return symbol_key(symbol+suffix)
        except ValueError:
            pass
    isin = item.get("isin")
    if suffix and isinstance(isin,str) and ISIN.fullmatch(isin):
        return isin+suffix
    return None


def resolve_equity(rows, symbol):
    ticker, _, mic = symbol.rpartition(".")
    explicit = len(mic)==4 and mic.startswith("X") and bool(ticker)
    base = ticker if explicit else symbol
    require(len(rows)==1 and rows[0].get("value")==base, "ticker no disponible")
    row = rows[0]
    options = [row] if row.get("status")=="resolved" else row.get("candidates",[])
    eligible = [r for r in options if r.get("assetType")=="stock" and r.get("isPrimary")
                and (not explicit or r.get("mic")==mic)]
    venues = ", ".join(base+"."+r["mic"] for r in eligible if r.get("mic"))
    require(len(eligible)==1,"se requiere una acción primaria inequívoca. "+venues)
    if ISIN.fullmatch(base):
        require(row.get("kind")=="isin" and eligible[0].get("canonicalKey")==base, "ISIN sin confirmar")
    return dict(eligible[0],value=base)


def primary_listing(profile, resolved):
    direct = profile.get("primaryListing")
    listed = [r for r in profile.get("listings") or [] if isinstance(r, dict) and r.get("isPrimary") is True]
    if direct is not None:
        require(isinstance(direct, dict) and direct.get("isPrimary") is True, "primaryListing incompatible")
    require(len(listed) <= 1 and (direct is not None or listed), "cotizacion primaria ambigua o ausente")
    for row in listed + ([direct] if direct is not None else []):
        # Milan search uses the operating MIC, the dossier can use its equity segment.
        mic = resolved.get("mic")
        same_venue = mic and (row.get("mic") == mic or (mic, row.get("mic")) == ("XMIL", "MTAA"))
        require(same_venue and all(resolved.get(k) and row.get(k) == resolved[k]
                                   for k in ("listingId", "currency")), "cotizacion primaria incompatible")
    return direct or listed[0]


def collect_statements(client, directory, instrument, dossier):
    """Retry a clipped response once, keeping an entire consistent FY vintage."""
    from .financial_hub_mapper import FINANCIAL_CODES, REQUIRED_CODES
    industry = dossier["profile"]["classification"]["fhClassification"]["industry"]["code"]
    financial = industry=="financials.banks" or industry.startswith("financials.insurance")
    required = FINANCIAL_CODES if financial else REQUIRED_CODES

    def request(start):
        refs, ends, clipped = [], [], False
        for key in STATEMENTS:
            args = dict(view="statements", instrumentId=instrument,
                        params=dict(period="FY", statement=key, fromYear=start))
            packet = capture_tool_call(client, "get_financials", args)
            refs.append(persist_capture(directory,packet))
            envelope = packet["raw_result"]["structuredContent"]["data"]
            data = envelope["data"]
            periods = data["periods"]
            ends.append(periods[-1]["periodEnd"] if periods else None)
            lists = (envelope.get("_truncated") or {}).get("lists",{})
            if "data.rows" in lists and (financial or key!="ratios"):
                clipped |= bool(required[key] - {row["code"] for row in data["rows"]})
        return refs,ends,clipped

    try:
        original, ends, clipped = request(2015)
    except FinancialHubMCPError as exc:
        if "RESPUESTA_DEMASIADO_GRANDE" not in str(exc):
            raise
        return request(datetime.now(timezone.utc).year-7)[0]
    if not clipped or not all(ends) or len(set(ends))!=1:
        return original
    start = date.fromisoformat(ends[0]).year-5
    if start<=2015:
        return original
    try:
        retry, new_ends, still_clipped = request(start)
    except FinancialHubMCPError:
        return original
    return retry if not still_clipped and new_ends==ends else original


def collect(client, directory, symbol):
    refs = []

    def read(tool, **args):
        packet = capture_tool_call(client, tool, args)
        refs.append(persist_capture(directory, packet))
        return packet["raw_result"]["structuredContent"]["data"]

    ticker, _, mic = symbol.rpartition(".")
    base = ticker if ticker and len(mic)==4 and mic.startswith("X") else symbol
    kind = "isin" if ISIN.fullmatch(base) else "ticker"
    rows = read("search", mode="resolve", params={"identifiers":[{"kind":kind,"value":base}]})["data"]
    resolved = resolve_equity(rows,symbol)
    instrument, listing = resolved["instrumentId"], resolved["listingId"]
    dossier = read("get_asset", view="dossier", instrumentId=instrument, blocks=["profile","news","earnings","events","holders","estimates","facts"])
    refs.extend(collect_statements(client,directory,instrument,dossier))
    refs.append(persist_capture(directory, capture_daily_history(client, listing)))
    read("get_prices", kind="quotes", listingIds=[listing], includeDay=True)
    read("get_positioning",kind="board",ref=f"instrument:{instrument}")
    if (dossier.get("news") or {}).get("unavailable"):
        try:
            read("get_asset", view="news", instrumentId=instrument, params={"pageSize": 10})
        except FinancialHubMCPError:
            pass  # Optional context. The price and accounting packets remain usable.
    try:
        read("get_financials",view="facts",ref=f"instrument:{instrument}",
             params=dict(periods="FY",fromYear=2015,toYear=datetime.now(timezone.utc).year,
                         metrics=["revenue","net_income"]))
    except FinancialHubMCPError:
        pass  # An unconfirmed filing date stays unknown.
    return refs


def decode(refs, symbol, stamp, *, modern=False, allow_partial=False, sector_models=False, forward_inputs=False,
           capital_budget=True, review=None):
    require(len(refs) in (8,9,10,11) and all(map(verify_capture, refs)), "capturas incompletas")
    packets = [json.loads(Path(r["path"]).read_bytes()) for r in refs]
    def get(i, dataset):
        p = packets[i]
        obj = p["raw_result"]["structuredContent"]
        require(obj["dataset"]==dataset and p["tool"]==dataset.split(".")[0], "dataset inesperado")
        require(timedelta(0)<=stamp-datetime.fromisoformat(p["captured_at"])<timedelta(minutes=10), "captura fuera de ventana")
        return obj["data"]

    resolved = resolve_equity(get(0,"search.resolve")["data"],symbol)
    instrument, listing, currency = (resolved[k] for k in ("instrumentId","listingId","currency"))
    dossier = get(1,"get_asset.dossier")
    info = dossier["profile"]
    identity = info["identity"]
    primary_listing(info, resolved)
    identifier = identity.get("isin") if ISIN.fullmatch(resolved["value"]) else identity["symbol"]
    require(dossier["instrumentId"]==instrument
            and identifier==resolved["value"] and identity["currency"]==currency and identity["active"]
            and identity["assetType"]=="stock", "identidad o moneda incompatible")
    classification = info["classification"]["fhClassification"]
    code = classification["industry"]["code"]
    profile = dict(symbol=symbol, longName=identity["name"], quoteType="EQUITY",
                   sector=classification["sector"]["name"], industry=(info["classification"].get("industry") or classification["industry"]["name"])+" ("+code.replace("."," ")+")",
                   country=identity.get("country"))
    if modern:
        profile.update(mic=resolved["mic"],listing_id=listing,instrument_id=instrument)
    if sector_models and code=="tech.chips":
        profile["industry"] += " · Semiconductores"
    if sector_models and (code=="financials.banks" or code.startswith("financials.insurance")):
        profile["book_equity_proxy"] = True
    require(code and profile["sector"], "clasificación incompleta")
    with_facts=len(refs)>=10 and packets[-1]["tool"]=="get_financials"
    base_count=len(refs)-int(with_facts)
    require(base_count in (8,9,10),"capturas adicionales inesperadas")
    if base_count>=9:
        management = get(8,"get_positioning.board" if packets[8]["tool"]=="get_positioning" else "get_asset.managers")["data"]
        require(management["instrumentId"]==instrument,"equipo directivo de otro emisor")
        from .hub_engines import context
        if base_count==10:
            require(packets[9]["arguments"].get("instrumentId")==instrument, "noticias de otro emisor")
            dossier = dossier | dict(news=get(9,"get_asset.news"))
        profile.update(context(dossier,management,stamp))
        if modern:
            # Related-asset feeds also include ETF roundups and unrelated headlines.
            names = [identity["symbol"], identity["name"].split()[0]]
            terms = [re.escape(n) for n in names if len(n)>=3 and n.lower() not in ("the","inc","and")]
            profile["news"] = [n for n in profile["news"] if any(
                re.search(r"(?<!\w)"+term+r"(?!\w)",n["title"],re.I) for term in terms)]
    try:
        if review is not None:
            from .hub_sectors import policy
            income = get(2,"get_financials.statements")["data"]
            require(income["instrumentId"]==instrument,"cuenta de resultados de otro emisor")
            review.update(policy(code,income["rows"]))
        revised = capital_budget and forward_inputs and not profile.get("book_equity_proxy")
        years = _statements(get, packets, refs, instrument, currency, stamp, profile, modern, revised)
        if forward_inputs:
            from .hub_outlook import consensus
            years[0]["consensus"] = consensus(dossier.get("estimates"), instrument, currency,
                years[0], stamp.date(), financial=bool(profile.get("book_equity_proxy")))
            if revised:
                years[0]["capital_budget"] = "OPERATING_WC_V1"
            for year in years:
                v = year["values"]
                components = ("short_term_borrowings", "current_portion_long_term_debt")
                if "current_debt_total" not in v and all(k in v for k in components):
                    v["current_debt_total"] = sum(v[k] for k in components)
                    year["lineage"]["current_debt_total"] = dict(inputs=list(components), formula="sum")
    except ValueError as exc:
        if not allow_partial:
            raise
        if review is not None and not review:
            review.update(code=code,method="Sin conciliar",block=None)
        profile["accounting_error"] = str(exc)
        years = []
    chart = get(6,"get_prices.bars")
    bars = chart["bars"]
    require(chart["listingId"]==listing and chart["resolution"]=="1d" and chart["adjustment"]=="split_adjusted"
            and not chart.get("truncated") and len({len(bars[k]) for k in "tcv"})==1, "histórico incompatible")
    if len(bars["t"])<757:
        raise InsufficientHistory(f"Financial Hub MCP aporta {len(bars['t'])} barras. Se requieren al menos 757 sesiones cerradas.")
    series = []
    require(bars["t"]==sorted(set(bars["t"])), "Fechas duplicadas o desordenadas")
    for day, close, volume in zip(bars["t"], bars["c"], bars["v"]):
        require(date.fromisoformat(day).isoformat()==day, "Fecha diaria inválida")
        at = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
        if series and (at-series[-1]["at"]).days>10:
            raise InsufficientHistory(f"Histórico discontinuo entre {series[-1]['at'].date()} y {at.date()}.")
        require(at.date()<=stamp.date() and (not series or at>series[-1]["at"])
                and type(close) in (float,int) and isfinite(close) and close>0
                and (volume is None or type(volume) in (float,int) and isfinite(volume) and volume>=0), "barra inválida")
        if at.date()<stamp.date():
            series.append(dict(at=at,close=close,adjusted_close=close,volume=volume))
    for i, row in enumerate(series):
        for key, field in (("o","open"),("h","high"),("l","low")):
            require(len(bars[key])==len(bars["t"]), "OHLC desalineado")
            row[field] = bars[key][i]
    if len(series)<757 or stamp-series[-1]["at"]>=timedelta(days=6):
        raise InsufficientHistory("No hay 757 sesiones cerradas con un precio reciente en Financial Hub.")
    q, = get(7,"get_prices.quotes")["data"]
    at = datetime.fromisoformat(q["asOf"].replace("Z","+00:00"))
    close_only = (q.get("priceSource")=="daily_close" and q["tradingDate"]==series[-1]["at"].date().isoformat()
                  and q["price"]==series[-1]["close"] and q.get("marketPhase")!="regular")
    require(q["listingId"]==listing and (q.get("stale") is False or close_only) and timedelta(0)<=stamp-at<timedelta(days=5),
            "cotización caducada")
    quote = Quote(symbol,decimal(q["price"],positive=True),currency,at,DEFAULT_ENDPOINT,"Financial Hub MCP",
                  q["priceSource"],stamp,session_open=q.get("marketPhase")=="regular" and q.get("stale") is False)
    filtered = causal_noise_filter([dict(date=b["at"].date().isoformat(),value=b["close"]/a["close"]-1)
                                    for a,b in zip(series,series[1:])],window=31)
    return profile, identity, quote, years, series, filtered


def style_pages(services,state,page_size=5):
    """Keep independent cursors. A screen is a lead, never an entry decision."""
    from ..portfolio.hub_styles import LARGE_CAP_EUR,GROWTH_CAGR
    filters = {"VALUE":("fcfYield",.05),"GROWTH":("revenueGrowth",GROWTH_CAGR),
               "LARGE_CAP":("marketCapEur",LARGE_CAP_EUR)}
    cursors = dict(state.get("cursors",{}))
    captures, errors, candidates = {},{},{}
    for style,(field,minimum) in filters.items():
        args = dict(universe="equities",pageSize=page_size,sort=[dict(field="marketCapEur",direction="desc")],
                    filters=[dict(field=field,min=minimum)])
        if cursors.get(style):
            args["cursor"] = cursors[style]
        try:
            packet = capture_tool_call(services.financial_hub_mcp,"screen",args)
            page = packet["raw_result"].get("structuredContent",{}).get("data")
            if not isinstance(page,dict) or not isinstance(page.get("data"),list):
                raise FinancialHubMCPError("Página de acciones incompleta")
            captures[style] = persist_capture(services.db.settings.storage/"financial-hub",packet)
        except FinancialHubMCPError as exc:
            errors[style] = str(exc)[:180]
            continue
        cursor = page.get("nextCursor")
        cursors[style] = cursor if cursor!=args.get("cursor") else None
        for item in page["data"]:
            if not isinstance(item,dict) or not item.get("listingId"):
                continue
            symbol = research_identifier(item)
            if symbol:
                lead = candidates.setdefault(item["listingId"],dict(symbol=symbol,sources=[]))
                if style not in lead["sources"]:
                    lead["sources"].append(style)
    if not captures:
        raise FinancialHubMCPError("No se pudo completar ningún rastreo: "+str(errors))
    return candidates,dict(cursors=cursors,captures=captures,errors=errors)


def discover(services, slot):
    """Advance the three screens and commit their deduplicated jobs atomically."""
    from ..db import Jsonb
    key = "hub_style_discovery_v1"
    prior = services.db.one("SELECT value FROM app_config WHERE key=%s",(key,))
    state = prior["value"] if prior else {}
    if state.get("slot",-1)>=slot:
        return {"status":"ALREADY_SCANNED"}
    workload = services.db.one("""SELECT
        coalesce((SELECT (value #>> '{deployment,behind}')::bigint FROM app_config
                  WHERE key='hub_forward_book'),0) AS behind,
        count(*) AS busy FROM job WHERE kind='research' AND state IN ('QUEUED','RUNNING','RETRY')""")
    size = 10 if workload["behind"]>0 and workload["busy"]<5 else 5
    candidates,next_state = style_pages(services,state,size)
    next_state["page_size"] = size
    with services.db.transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",(key,))
        latest = conn.execute("SELECT value FROM app_config WHERE key=%s",(key,)).fetchone()
        if (latest["value"] if latest else {})!=state:
            return {"status":"ALREADY_SCANNED"}
        # Rotate a previously verified listing back through the pipeline daily.
        # This gives the online model matured observations beyond initial discovery.
        known = conn.execute("""WITH known AS (
            SELECT symbol,max(as_of) AS last_report FROM analysis WHERE snapshot ? 'hub_parameters'
            GROUP BY symbol HAVING max(as_of)<now()-interval '24 hours')
            SELECT symbol FROM known WHERE NOT EXISTS (
                SELECT 1 FROM job WHERE kind='research' AND payload->>'symbol'=known.symbol
                AND created_at>=now()-interval '24 hours')
            ORDER BY last_report,symbol LIMIT 2""").fetchall()
        symbols = []
        for old in known:
            symbol = old["symbol"]
            services.queue.enqueue("research",dict(symbol=symbol,automatic=True),
                                   f"hub-return:{slot}:{symbol}",connection=conn,priority=5)
        recent = conn.execute("""SELECT DISTINCT snapshot #>> '{company,listing_id}' AS listing
            FROM analysis WHERE as_of>=now()-interval '24 hours'""").fetchall()
        reviewed = {r["listing"] for r in recent}
        busy = {r["symbol"] for r in conn.execute("""SELECT DISTINCT payload->>'symbol' AS symbol
            FROM job WHERE kind='research' AND (state IN ('RUNNING','QUEUED','RETRY')
            OR (created_at>=now()-interval '24 hours' AND state='DONE' AND result->>'status'='PRICE_ONLY'))""")}
        for listing,lead in candidates.items():
            symbol = lead["symbol"]
            if symbol not in busy and str(listing) not in reviewed and symbol not in symbols:
                symbols.append(symbol)
                services.queue.enqueue("research",dict(symbol=symbol,automatic=True,screens=lead["sources"]),
                                       f"hub-auto:{slot}:{symbol}",connection=conn,priority=3)
        next_state.update(slot=slot,symbols=symbols,leads=list(candidates.values()))
        conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                     DO UPDATE SET value=excluded.value,updated_at=now()""",(key,Jsonb(next_state)))
    return dict(status="SCANNED",symbols=symbols,errors=next_state["errors"],leads=next_state["leads"])


def screen_pages(client, directory, arguments):
    """Fetch up to the requested number of distinct listings with per-page provenance."""
    limit = arguments["pageSize"]
    size = min(limit, 25)
    rows, references, captures, seen = {}, {}, [], set()
    cursor = total = None
    while len(rows) < limit and len(captures) < 12:
        args = arguments | {"pageSize":min(size, limit-len(rows))}
        if cursor:
            args["cursor"] = cursor
        try:
            packet = capture_tool_call(client, "screen", args)
        except FinancialHubMCPError as exc:
            if args["pageSize"]<=1 or not any(code in str(exc) for code in
                                              ("RESPUESTA_DEMASIADO_GRANDE","RESPONSE_TOO_LARGE")):
                raise
            size = args["pageSize"]//2
            continue
        reference = persist_capture(directory, packet)
        captures.append(reference)
        page = packet["raw_result"].get("structuredContent",{}).get("data")
        if not isinstance(page,dict) or not isinstance(page.get("data"),list):
            raise FinancialHubMCPError("Financial Hub devolvió una página de acciones incompleta.")
        if total is None:
            total = page.get("total")
        for row in page["data"]:
            listing = row.get("listingId") if isinstance(row,dict) else None
            if listing and row.get("symbol") and listing not in rows:
                rows[listing] = row
                references[listing] = reference
                if len(rows)==limit:
                    break
        cursor = page.get("nextCursor")
        if not cursor or cursor in seen or not page["data"]:
            break
        seen.add(cursor)
    return list(rows.values()), references, captures, total, cursor


def lookup(services, query):
    from ..db import now, upsert_instruments
    folder = services.db.settings.storage/"financial-hub"
    packet = capture_tool_call(services.financial_hub_mcp,"screen",
                               dict(universe="equities",pageSize=30,q=query.strip()))
    persist_capture(folder,packet)
    matches = packet["raw_result"]["structuredContent"]["data"]["data"]
    if not matches:
        packet = capture_tool_call(services.financial_hub_mcp,"search",dict(mode="resolve",
            params=dict(identifiers=[dict(kind="ticker",value=query.strip().upper())])))
        persist_capture(folder,packet)
        matches = [dict(r,symbol=r["value"]) for r in packet["raw_result"]["structuredContent"]["data"]["data"]
                   if r.get("status")=="resolved" and r.get("assetType")=="stock"]
    stamp = now()
    rows = [dict(symbol=r["symbol"],name=r["name"],currency=r.get("currency"),isin=r.get("isin"),
                 exchange=r.get("mic"),country=r.get("country"),source_url=DEFAULT_ENDPOINT,observed_at=stamp)
            for r in matches if r.get("symbol") and r.get("name")]
    with services.db.transaction() as conn:
        upsert_instruments(conn,rows)
    return dict(status="COMPLETE",count=len(rows),source="financial-hub-mcp")


def verify_fiscal_window(periods, lists, params, stamp):
    """The latest filed fiscal year can lag January 1 by more than one year."""
    require(bool(periods) and set(lists)<={"data.periods","data.rows"}, "recorte fiscal no identificable")
    if "data.periods" in lists:
        meta = lists["data.periods"]
        require(meta.get("kept")==len(periods) and meta.get("total",len(periods))>=len(periods),
                "conteo de periodos no conciliado")
        labels = [int(p["fiscalLabel"]) for p in periods]
        require(labels[0]==params.get("fromYear",2015) and
                all(b==a+1 for a,b in zip(labels,labels[1:])), "ventana fiscal discontinua")
        require(params.get("toYear",stamp.year)>=stamp.year, "consulta fiscal con final histórico")
    age = (stamp.date()-date.fromisoformat(periods[-1]["periodEnd"])).days
    require(0<=age<=550,"último ejercicio futuro o con más de 550 días")


def _statements(get, packets, refs, instrument, currency, stamp, profile, modern, capital_budget=False):
    sections = {}
    financial = bool(profile.get("book_equity_proxy"))
    for i, key in enumerate(STATEMENTS, 2):
        envelope = get(i,"get_financials.statements")
        data = envelope["data"]
        require(data["instrumentId"]==instrument and data["period"]=="FY"
                and packets[i]["arguments"]["params"]["statement"]==key, "estado de otro instrumento o periodo")
        if capital_budget and key=="BS" and data["periods"]:
            debt = data["periods"][-1].get("debt") or {}
            if debt.get("status") in {"incomplete", "not_published"}:
                reason = {"missing_short_term_debt":"Falta la deuda a corto plazo.",
                          "missing_debt":"No se ha publicado el desglose de deuda."}.get(
                              debt.get("cause"),"El proveedor indica deuda incompleta.")
                require(False, f"{reason} No se puede verificar la deuda total de {data['periods'][-1]['fiscalLabel']}.")
        if capital_budget and key=="ratios":
            from .financial_hub_mapper import REQUIRED_CODES
            missing = REQUIRED_CODES[key] - {row["code"] for row in data["rows"]}
            if missing:
                profile["missing_provider_ratios"] = sorted(missing)
        # Some responses trim older fiscal years. Accept only the complete requested FY window.
        if envelope.get("_truncated"):
            lists = envelope["_truncated"]["lists"]
            if "data.rows" in lists:
                # The CF view can clip an unrelated row. Require every CF field used in analysis.
                from .financial_hub_mapper import FIELD_MAP
                required = {code for section,code in FIELD_MAP.values() if section=="CF"}
                if modern:
                    from .financial_hub_mapper import FINANCIAL_CODES, REQUIRED_CODES
                    required = (FINANCIAL_CODES if financial else REQUIRED_CODES)[key]
                missing = required - {r["code"] for r in data["rows"]}
                require((modern or key=="CF") and lists["data.rows"]["kept"]==len(data["rows"])
                        and (not missing or (capital_budget and key=="ratios")),
                        f"filas contables truncadas en {key}. Faltan {', '.join(sorted(missing)) or 'filas verificables'}.")
                if modern:
                    profile.setdefault("trimmed_statements", []).append(key)
                else:
                    profile["partial_cash_flow"] = True
            verify_fiscal_window(data["periods"],lists,packets[i]["arguments"]["params"],stamp)
        sections[key] = dict(status="AVAILABLE", capture=refs[i], data=packets[i]["raw_result"]["structuredContent"])
    mapped = map_annual_statements(sections, expected_currency=currency, consolidated=modern,
                                   financial=financial, capital_budget=capital_budget,as_of=stamp)
    if len(refs)>=10 and packets[-1]["tool"]=="get_financials":
        from .hub_filings import reconcile
        args=packets[-1]["arguments"]
        require(args.get("view")=="facts" and args.get("ref")==f"instrument:{instrument}",
                "documentos de otro emisor")
        facts=get(-1,"get_financials.facts")["data"]
        reconcile(mapped["annual"],sections,facts,stamp,refs[-1]["sha256"])
    require(not modern or len(mapped["annual"]) >= 4, "menos de cuatro ejercicios comparables")
    require(not mapped["failed_checks"] and not mapped["missing_inputs"],
            f"descuadre o campos insuficientes {mapped['missing_inputs']} {mapped['failed_checks'][:1]}")
    years = mapped["annual"]
    for row in years:
        end = date.fromisoformat(row["period_end"])
        require(end<=stamp.date() and (not row["published_on"] or end<=date.fromisoformat(row["published_on"][:10])<=stamp.date()),
                "fecha contable imposible")
        values = row["values"]
        if "capex" in values:
            values["capex"] = abs(values["capex"])
        if "common_equity" in values:
            values["equity"] = values["common_equity"]
        row.update(balance=row["checks"][0]["status"], disagreements=[], observations={
            k:dict(source="financial-hub-mcp", tag=v.get("code",k), value=values[k], unit=v.get("unit"),
                   published_on=row["published_on"], accession=None, period_end=row["period_end"])
            for k,v in row["lineage"].items()})
    require(years[0]["balance"]=="PASS" and (stamp.date()-date.fromisoformat(years[0]["period_end"])).days<=550,
            "balance insuficiente o antiguo")
    return years


def preview_prices(content, listing_id, today):
    from statistics import stdev
    from math import sqrt
    data = content["data"]
    require(content["dataset"]=="get_prices.bars" and data["listingId"]==listing_id
            and data["resolution"]=="1d" and data["adjustment"]=="split_adjusted"
            and not data.get("truncated"), "histórico incompatible")
    dates, values = data["bars"]["t"], data["bars"]["c"]
    require(len(dates)==len(values) and dates==sorted(set(dates)) and len(dates)<=400, "serie desalineada")
    points = []
    for day, close in zip(dates,values):
        when = date.fromisoformat(day)
        require(when<=today and type(close) in (float,int) and isfinite(close) and close>0, "barra inválida")
        if when<today:
            points.append((day,close))
    require(len(points)>=3, "serie insuficiente")
    closes = [v for _,v in points]
    peak, drawdown = closes[0], 0.
    for price in closes:
        peak=max(peak,price)
        drawdown=min(drawdown,price/peak-1)
    returns = [b/a-1 for a,b in zip(closes,closes[1:])]
    return dict(dates=[day for day,_ in points],closes=closes,change=closes[-1]/closes[0]-1,
                volatility=stdev(returns)*sqrt(252),drawdown=drawdown)
