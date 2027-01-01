from contextlib import asynccontextmanager
import csv
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from io import StringIO
import re
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from finding_alphas.config import Settings
from finding_alphas.db import Jsonb, now
from finding_alphas.jobs.scheduler import SCHEDULER_HEARTBEAT_MAX_AGE
from finding_alphas.market_data.models import symbol_key
from finding_alphas.portfolio.accounting import TRADE_CASH_SQL
from finding_alphas.portfolio.ledger import MIN_PURCHASE_CENTS
from finding_alphas.portfolio.marks import portfolio_nav
from finding_alphas.portfolio.policy import STRATEGIES
from finding_alphas.portfolio.positions import closed_positions, position_document, summarize_positions
from finding_alphas.research.instruments import warrant
from finding_alphas.research.service import canonical, RESEARCH_VERSION
from finding_alphas.research.valuation import ModelInputs
from finding_alphas.reporting.screen_metrics import EVALUATION_KEY, MARKET_DEPTH_KEY, screen_metrics
from finding_alphas.services import Services
from .schemas import DividendPayment, EnableRequest, ListingSearch, MatrixRequest, PaperExit, PaperScheduledBuy, ReplayRequest, ResearchRequest, WarrantRequest,QuantModeRequest,AlphaPipelineRequest
from .schemas import FinancialModelsRequest, QuantIntegrationsRequest


QUANT_SUITE_KEY = "quant_suite:latest"
FINANCIAL_HUB_READ_TOOLS = frozenset({
    "fetch", "get_asset", "get_derivatives", "get_documents", "get_financials", "get_funds",
    "get_markets", "get_pension_and_managed_portfolios", "get_positioning", "get_prediction_markets",
    "get_prices", "get_rates_macro", "screen", "search",
})


def build_app(settings=None, *, with_worker=False):
    settings = settings or Settings()
    services = Services(settings)

    @asynccontextmanager
    async def lifespan(_app):
        services.db.open()
        if settings.launch_authority:
            from finding_alphas.portfolio.journal import backfill_journal
            backfill_journal(services.db)
        stop=thread=None
        try:
            if with_worker:
                from threading import Event,Thread
                from finding_alphas.jobs.worker import Worker
                stop=Event()
                thread=Thread(target=Worker(services).run,args=(stop,),name="paper-worker")
                _app.state.worker_thread=thread
                # Schema transaction is committed before any worker can write.
                # API and worker share the thread-safe pool and one migration.
                thread.start()
            yield
        finally:
            if stop is not None:
                stop.set();thread.join()
            services.db.close()

    app = FastAPI(title="Finding Alphas",version="2.0.0",lifespan=lifespan,
                  docs_url=None,redoc_url=None,openapi_url="/api/openapi.json")
    app.state.services = services
    from finding_alphas.research.hub_validation import cached_audit
    price_audit = cached_audit(services.db)

    @app.get("/api/validation/prices")
    def price_validation():
        return price_audit()

    @app.exception_handler(RequestValidationError)
    async def validation_failure(request,exc):
        if request.url.path.startswith("/api/portfolio/email-notifications"):
            return JSONResponse(dict(detail=[dict(loc=e["loc"],msg=e["msg"],type=e["type"]) for e in exc.errors()]),status_code=422)
        return JSONResponse(jsonable_encoder(dict(detail=exc.errors())),status_code=422)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost","127.0.0.1","[::1]","testserver"])
    app.add_middleware(GZipMiddleware,minimum_size=850,compresslevel=4)

    @app.middleware("http")
    async def protection(request: Request, call_next):
        if request.method not in {"GET","HEAD","OPTIONS"}:
            origin = request.headers.get("origin")
            if (origin and origin!=str(request.base_url).rstrip("/")) or request.headers.get("sec-fetch-site")=="cross-site":
                return JSONResponse({"detail":"Origen externo no autorizado."},status_code=403)
            try:
                length = int(request.headers.get("content-length","0"))
            except ValueError:
                return JSONResponse({"detail":"Tamaño de petición no válido."},status_code=400)
            limit = 8*1024*1024 if request.url.path=="/api/brain/documents" and request.method=="POST" else 64_000
            if length<0 or length>limit or request.headers.get("transfer-encoding"):
                return JSONResponse({"detail":"Petición demasiado grande."},status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Content-Security-Policy"]=(
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"]="no-store"
        elif request.url.path.startswith("/assets/") and response.status_code==200:
            response.headers["Cache-Control"]="public, max-age=31536000, immutable"
        return response

    def saved(identifier):
        row = services.db.one("SELECT snapshot,snapshot_hash FROM analysis WHERE id=%s",(identifier,))
        if not row:
            raise HTTPException(404,"Análisis no encontrado.")
        result = row["snapshot"]
        if sha256(canonical(result).encode()).hexdigest()!=row["snapshot_hash"]:
            raise HTTPException(409,"El análisis guardado no supera la verificación de integridad.")
        from finding_alphas.research.math_approval import review_snapshot
        if settings.offline_replay and "data_source_policy" not in result and "hub_parameters" not in result:
            return result
        if not result.get("hub_parameters") or not review_snapshot(result)["delivery_allowed"]:
            raise HTTPException(409,"Expediente sin aprobación matemática MCP vigente.")
        return result

    @app.get("/api/health")
    def health():
        from finding_alphas.portfolio.policy import TRADE_DISCIPLINE_VERSION
        services.db.one("SELECT 1")
        return {"status":"OK","mode":"PAPER","version":"2.0.0","research_version":RESEARCH_VERSION,
                "trade_discipline":TRADE_DISCIPLINE_VERSION,
                "resources":{"mode":settings.resource_mode,"workers":settings.worker_count,
                             "numeric_threads":settings.numeric_threads}}

    @app.get("/api/sources/financial-hub-mcp")
    def financial_hub_mcp_status():
        """Discover the configured MCP tools without exposing the configured token."""
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        try:
            server = services.financial_hub_mcp.connect()
            tools = services.financial_hub_mcp.list_tools()
        except FinancialHubMCPError as exc:
            raise HTTPException(503, str(exc)) from exc
        from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY, EQUITY_RESEARCH_READY
        return {"status":"CONNECTED", "endpoint":settings.financial_hub_mcp_url,
                "authenticated":bool(settings.financial_hub_mcp_token) or services.financial_hub_oauth.connected,
                "refresh_session_persisted":services.financial_hub_oauth.refresh_persisted,
                "authorization_lifetime":"Se renueva mientras Financial Hub mantenga válido el refresh token; el proveedor puede revocarlo o exigir nuevo acceso.",
                "model_pipeline_ready":EQUITY_RESEARCH_READY, "full_execution_pipeline_ready":MODEL_PIPELINE_READY,
                "research_state":"MCP_PRIMARY_EQUITIES","execution_ready":False,
                "server":server,
                "tools":[{"name":item.get("name"),"description":item.get("description"),
                           "inputSchema":item.get("inputSchema",{})} for item in tools]}

    @app.get("/api/sources/financial-hub-mcp/pipeline")
    def financial_hub_pipeline_status():
        from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY, EQUITY_RESEARCH_READY
        raw_dir = settings.storage / "financial-hub" / "raw"
        captures = len(list(raw_dir.glob("*.json"))) if raw_dir.is_dir() else 0
        from finding_alphas.adapters.financial_models import ENGINES
        from finding_alphas.research.hub_engines import EXPECTED
        recent = services.db.all("""
            SELECT symbol, as_of, snapshot #> '{external_engines,results}' AS results
            FROM analysis WHERE snapshot->>'version'=%s
              AND as_of BETWEEN now()-interval '24 hours' AND now()
            ORDER BY as_of DESC,id DESC
        """, (RESEARCH_VERSION,))
        engines = {}
        for name in ENGINES:
            statuses = [(row["results"] or {}).get(name, {}).get("status") for row in recent]
            last = next((i for i, status in enumerate(statuses) if status == EXPECTED[name]), None)
            engines[name] = dict(latest_status=statuses[0] if statuses else None,
                                 latest_completed=last == 0,
                                 completed=sum(status == EXPECTED[name] for status in statuses),
                                 last_success_at=recent[last]["as_of"] if last is not None else None,
                                 last_success_symbol=recent[last]["symbol"] if last is not None else None)
        jobs = services.db.all("""
            SELECT state, count(*) AS total FROM job WHERE kind='research'
            AND created_at BETWEEN now()-interval '24 hours' AND now() GROUP BY state
        """)
        return {"source_policy":"FINANCIAL_HUB_MCP_ONLY", "model_pipeline_ready":EQUITY_RESEARCH_READY, "full_execution_pipeline_ready":MODEL_PIPELINE_READY,
                "research_state":"MCP_PRIMARY_EQUITIES", "execution_ready":False,
                "archived_raw_captures":captures,
                "activity_24h":dict(reports=len(recent), engines=engines,
                                    research_jobs={row["state"]:row["total"] for row in jobs}),
                "next_step":"Análisis de acciones primarias activo. Ejecución pendiente de validar FX, acciones y eventos corporativos."}

    @app.get("/api/sources/financial-hub-mcp/login")
    def financial_hub_mcp_login():
        """Start Financial Hub's documented browser authorization-code + PKCE flow."""
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        try:
            return RedirectResponse(services.financial_hub_oauth.authorization_url(), status_code=302)
        except FinancialHubMCPError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/api/sources/financial-hub-mcp/read")
    def financial_hub_mcp_read(body: dict):
        """Run a read-only Financial Hub tool and archive its untouched MCP result."""
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        from finding_alphas.research.financial_hub_pipeline import capture_tool_call, persist_capture
        name, arguments = body.get("name"), body.get("arguments")
        if name not in FINANCIAL_HUB_READ_TOOLS or not isinstance(arguments, dict):
            raise HTTPException(422, "La herramienta debe ser de lectura y los argumentos deben ser un objeto.")
        try:
            packet = capture_tool_call(services.financial_hub_mcp, name, arguments)
            reference = persist_capture(settings.storage / "financial-hub", packet)
            return jsonable_encoder({"capture": reference, "packet": packet})
        except FinancialHubMCPError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.get("/api/sources/financial-hub-mcp/callback")
    def financial_hub_mcp_callback(code: str | None = None, state: str | None = None,
                                   error: str | None = None, iss: str | None = None):
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        if error:
            raise HTTPException(400, "Financial Hub no completó la autorización. Inicia de nuevo la conexión.")
        if not code or not state:
            raise HTTPException(400, "La respuesta OAuth está incompleta.")
        try:
            services.financial_hub_oauth.complete(code=code, state=state, issuer=iss)
            server = services.financial_hub_mcp.connect()
            tools = services.financial_hub_mcp.list_tools()
        except FinancialHubMCPError as exc:
            raise HTTPException(503, str(exc)) from exc
        return HTMLResponse("""<!doctype html><html lang="es"><meta charset="utf-8"><title>Financial Hub conectado</title>
<main style="font:16px system-ui;max-width:620px;margin:12vh auto;padding:24px;color:#172a43">
<h1>Financial Hub conectado</h1><p>Autorización completada. El catálogo MCP está disponible para Finding Alphas.</p>
<p>Herramientas detectadas: <strong>""" + str(len(tools)) + """</strong></p>
<a href="/">Volver a Finding Alphas</a></main></html>""")

    @app.get("/api/overview")
    def overview():
        totals = services.db.one("""
            SELECT (SELECT count(*) FROM analysis) AS analyses,
                   (SELECT count(*) FROM job WHERE state IN ('QUEUED','RETRY','RUNNING')) AS pending
        """)
        markets = services.db.all("""
            SELECT country,count(*) AS listings FROM instrument WHERE active AND symbol NOT LIKE 'LEI.%'
            GROUP BY country ORDER BY count(*) DESC, country
        """)
        coverage = [row for row in markets if row["country"] is not None]
        totals.update(instruments=sum(row["listings"] for row in markets), countries=len(coverage))
        recent = services.db.all("""
            SELECT id,symbol,as_of,snapshot->>'name' AS name,snapshot->>'status' AS status,
                   snapshot->'valuation'->'upside' AS upside,snapshot->'quote'->>'currency' AS currency,
                   snapshot->'quote'->>'price' AS price
            FROM (SELECT * FROM analysis ORDER BY created_at DESC,id DESC LIMIT 8) latest
            ORDER BY created_at DESC,id DESC
        """)
        account = services.db.one("""
            SELECT cash_cents,initial_cents,reserve_cents,enabled,write_authority,managed,imported_from,
                   greatest(0,cash_cents-reserve_cents) AS available_cents,
                   (SELECT count(*) FROM paper_lot) AS lots FROM paper_account WHERE id=1
        """)
        if account:
            account["effective_authority"]=account["write_authority"] and settings.launch_authority
        return dict(totals=totals,coverage=coverage[:12],recent=recent,account=account)

    @app.get("/api/instruments")
    def instruments(q: Annotated[str,Query(max_length=100)]="",
                    country: Annotated[str | None,Query(pattern="^[A-Z]{2}$")]=None,
                    limit: Annotated[int,Query(ge=1,le=100)]=30,
                    offset: Annotated[int,Query(ge=0,le=1_000_000)]=0):
        return services.universe.listings(q,country,limit,offset)

    @app.get("/api/markets")
    def markets():
        return services.db.all("""
            SELECT country,count(*) AS listings FROM instrument WHERE active AND country IS NOT NULL AND symbol NOT LIKE 'LEI.%'
            GROUP BY country ORDER BY country
        """)

    @app.get("/api/markets/depth")
    def market_depth(cached: bool = False):
        if cached:
            return screen_metrics(services.db, MARKET_DEPTH_KEY)
        return services.universe.depth()

    @app.post("/api/instruments/expand",status_code=202)
    def expand(data: ListingSearch):
        if not data.q.strip():
            raise HTTPException(422,"Introduce un símbolo o nombre.")
        return services.queue.enqueue("universe",{"source":"search","q":data.q.strip()},priority=12)

    @app.post("/api/research",status_code=202)
    def research(data: ResearchRequest):
        payload = data.model_dump(exclude={"symbol"})
        try:
            ModelInputs(**payload).validate()
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        return services.queue.enqueue("research",dict(symbol=data.symbol,model=payload),
                                      key=f"manual-research:{uuid4()}",priority=15,reuse_running=True)

    @app.get("/api/research")
    def research_list(q: Annotated[str,Query(max_length=80)]="",
                      limit: Annotated[int,Query(ge=1,le=100)]=25,current_only:bool=False,
                      offset: Annotated[int,Query(ge=0,le=50000)]=0):
        return services.db.all("""
            WITH reports AS (
                SELECT id,symbol,as_of,snapshot,created_at,row_number() OVER (
                    PARTITION BY coalesce(snapshot #>> '{company,listing_id}',symbol)
                    ORDER BY as_of DESC,id DESC) AS position
                FROM analysis WHERE snapshot->>'data_source_policy'='FINANCIAL_HUB_MCP_ONLY'
                AND snapshot ? 'hub_parameters' AND (symbol ILIKE %s OR snapshot->>'name' ILIKE %s)
                AND (NOT %s OR snapshot->>'version'=%s))
            SELECT id,symbol,as_of,snapshot->>'name' AS name,snapshot->>'status' AS status,
                   snapshot->>'version' AS version,snapshot->>'revision_of' AS revision_of,
                   snapshot->'valuation'->'upside' AS upside,snapshot->'quote'->>'currency' AS currency,
                   snapshot->'quote'->>'price' AS price,
                   snapshot #> '{thesis,combined_upside}' AS joint_upside,
                   (snapshot #>> '{thesis,subjective}')::float / NULLIF((snapshot #>> '{quote,price}')::float,0)-1 AS opinion_upside
            FROM reports WHERE NOT %s OR position=1 ORDER BY as_of DESC,created_at DESC,id DESC LIMIT %s OFFSET %s
        """,(f"%{q}%",f"%{q}%",current_only,RESEARCH_VERSION,current_only,limit,offset))

    @app.get("/api/price-studies")
    def price_studies(q: Annotated[str,Query(max_length=80)]="",
                      limit: Annotated[int,Query(ge=1,le=100)]=25,
                      offset: Annotated[int,Query(ge=0,le=50000)]=0):
        return services.db.all("""SELECT id,result->>'symbol' AS symbol,result->>'name' AS name,
            result->>'as_of' AS as_of,result->>'reason' AS reason,
            result #> '{synthesis,net_ev}' AS net_ev,result #> '{synthesis,conservative_ev}' AS stress
            FROM job WHERE kind='research' AND state='DONE' AND result->>'status'='PRICE_ONLY'
            AND (result->>'symbol' ILIKE %s OR result->>'name' ILIKE %s)
            ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s""",(f"%{q}%",f"%{q}%",limit,offset))

    @app.get("/api/screener/metrics")
    def screener_metrics():
        metrics = {
            "marketCapEur": "Capitalización (EUR)", "pe": "PER", "evEbitda": "EV/EBITDA",
            "pb": "Precio / valor contable", "ps": "Precio / ventas", "pFcf": "Precio / flujo de caja libre",
            "fcfYield": "Rentabilidad de flujo de caja libre", "dividendYield": "Rentabilidad por dividendo",
            "grossMargin": "Margen bruto", "operatingMargin": "Margen operativo", "netMargin": "Margen neto",
            "roe": "ROE", "roic": "ROIC", "revenueGrowth": "Crecimiento de ingresos",
            "epsGrowth": "Crecimiento del BPA", "debtToEquity": "Deuda / patrimonio",
            "netDebtToEbitda": "Deuda neta / EBITDA", "ret1y": "Rentabilidad 1 año",
            "vol1y": "Volatilidad 1 año", "maxDrawdown1y": "Caída máxima 1 año",
        }
        return {"source_policy":"FINANCIAL_HUB_MCP_ONLY",
                "metrics":[{"key":key,"label":label} for key,label in metrics.items()]}

    @app.get("/api/screener")
    def financial_screener(q: Annotated[str,Query(max_length=80)]="",
                           metric: Annotated[str,Query(max_length=40)]="marketCapEur",
                           minimum: float | None = None, maximum: float | None = None,
                           limit: Annotated[int,Query(ge=1,le=500)]=200):
        """Live Financial Hub equity screener; raw provider output is archived intact."""
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        from finding_alphas.research.financial_hub_pipeline import capture_tool_call, persist_capture
        from finding_alphas.research.hub_inputs import research_identifier
        metrics = screener_metrics()["metrics"]
        labels = {row["key"]: row["label"] for row in metrics}
        if metric not in labels:
            raise HTTPException(422,"Partida financiera no admitida.")
        captures=[]
        from math import isfinite
        if any(v is not None and not isfinite(v) for v in (minimum,maximum)):
            raise HTTPException(422,"Límites no válidos.")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise HTTPException(422,"El mínimo supera el máximo.")
        query=q.strip()
        listing_ids=set()
        if re.fullmatch(r"[A-Za-z0-9.\-]{1,25}",query):
            ticker, _, mic=query.upper().rpartition(".")
            explicit=bool(ticker and len(mic)==4 and mic.startswith("X"))
            value=ticker if explicit else query.upper()
            kind="isin" if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]",value) else "ticker"
            try:
                resolved=capture_tool_call(services.financial_hub_mcp,"search",{"mode":"resolve",
                    "params":{"identifiers":[{"kind":kind,"value":value}]}})
                captures.append(persist_capture(settings.storage/"financial-hub",resolved))
                resolved_rows=resolved["raw_result"].get("structuredContent",{}).get("data",{}).get("data",[])
                matches=[]
                for row in resolved_rows:
                    for item in ([row] if row.get("status")=="resolved" else row.get("candidates") or []):
                        if (item.get("assetType")=="stock" and item.get("isPrimary") is True
                                and item.get("listingId") and item.get("name")
                                and (not explicit or item.get("mic")==mic)):
                            matches.append(item)
                if matches:
                    listing_ids={m["listingId"] for m in matches}
                    query=matches[0]["name"]
            except FinancialHubMCPError as exc:
                raise HTTPException(503,str(exc)) from exc
        arguments = {"universe":"equities", "pageSize":min(limit,50),
                     "sort":[{"field":"marketCapEur","direction":"desc"}]}
        if query:
            arguments["q"] = query
        if minimum is not None or maximum is not None:
            filt = {"field":metric}
            if minimum is not None: filt["min"] = minimum
            if maximum is not None: filt["max"] = maximum
            arguments["filters"] = [filt]
        from finding_alphas.research.hub_inputs import screen_pages
        folder = settings.storage/"financial-hub"
        try:
            rows, references, pages, total, cursor = screen_pages(services.financial_hub_mcp,folder,arguments)
            captures.extend(pages)
            if listing_ids:
                selected = {row["listingId"]:row for row in rows if row["listingId"] in listing_ids}
                # A ticker may refer to independent primary listings with different legal names.
                for other in list(dict.fromkeys(m["name"] for m in matches if m["name"]!=query))[:5]:
                    extra, refs, pages, _, _ = screen_pages(services.financial_hub_mcp,folder,arguments | {"q":other})
                    captures.extend(pages)
                    for row in extra:
                        key = row["listingId"]
                        if key in listing_ids and key not in selected:
                            selected[key], references[key] = row, refs[key]
                rows = list(selected.values())[:limit]
                total, cursor = len(selected), None
        except FinancialHubMCPError as exc:
            raise HTTPException(503,str(exc)) from exc
        def metric_value(row):
            return row.get(metric) if metric in row else (row.get("fundamentals") or {}).get(metric)
        recent = {r["listing"]:r for r in services.db.all("""
            SELECT DISTINCT ON(snapshot #>> '{company,listing_id}') id,as_of,
                   snapshot #>> '{company,listing_id}' AS listing
              FROM analysis WHERE snapshot->>'version'=%s AND as_of BETWEEN now()-interval '24 hours' AND now()
               AND snapshot #>> '{company,listing_id}'=ANY(%s)
             ORDER BY snapshot #>> '{company,listing_id}',as_of DESC,id DESC""",
             (RESEARCH_VERSION,[str(r["listingId"]) for r in rows]))} if rows else {}
        return {"source_policy":"FINANCIAL_HUB_MCP_ONLY","metric":metric,"label":labels[metric],
                "count":len(rows),"total":total,"next_cursor":cursor,
                "results":[{"symbol":row.get("symbol"),"name":row.get("name"),"instrument_id":row.get("instrumentId"),
                    "recent":recent.get(str(row["listingId"])),"research_id":research_identifier(row),
                    "listing_id":row.get("listingId"),"mic":row.get("mic"),"isin":row.get("isin"),
                    "country":row.get("country"),"sector":row.get("sector"),"currency":row.get("currency"),"as_of":row.get("asOf"),
                    "value":metric_value(row),"fundamentals":row.get("fundamentals"),"returns":{k:v for k,v in row.items() if k.startswith("ret")},
                    "risk":{"vol1y":row.get("vol1y"),"maxDrawdown1y":row.get("maxDrawdown1y")},
                    "quality_flags":row.get("qualityFlags"),"valuation_basis":row.get("valuationBasis"),
                    "source_kind":row.get("finSourceKind"),"capture":references[row["listingId"]],"captures":captures} for row in rows],
                "status":"AVAILABLE" if rows else "NO_RESULTS","message":None if rows else "Financial Hub no devolvió resultados para esos filtros."}

    @app.get("/api/screener/prices/{listing_id}")
    def screener_prices(listing_id:int):
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        from finding_alphas.research.financial_hub_pipeline import capture_tool_call, persist_capture
        from finding_alphas.research.hub_inputs import preview_prices
        if listing_id<=0:
            raise HTTPException(422,"Cotización no válida.")
        try:
            packet = capture_tool_call(services.financial_hub_mcp,"get_prices",dict(
                kind="bars",listingId=listing_id,params=dict(range="1y",resolution="1d",pageSize=400)))
            ref = persist_capture(settings.storage/"financial-hub",packet)
            return preview_prices(packet["raw_result"]["structuredContent"],listing_id,now().date()) | dict(sha256=ref["sha256"])
        except FinancialHubMCPError as exc:
            raise HTTPException(503,str(exc)) from exc
        except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
            raise HTTPException(422,"Histórico incompleto o incompatible con esta cotización.") from exc

    @app.get("/api/screener/company/{instrument_id}")
    def screener_company_statements(instrument_id: int, symbol: Annotated[str,Query(max_length=24)]=""):
        """Fetch a traced MCP-only company dossier; each response is retained untouched."""
        from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
        from finding_alphas.research.financial_hub_pipeline import capture_tool_call, persist_capture
        from finding_alphas.adapters.financial_models import ENGINES, capabilities
        if instrument_id < 1:
            raise HTTPException(422,"Identificador de instrumento inválido.")

        def read(tool, arguments):
            try:
                packet=capture_tool_call(services.financial_hub_mcp,tool,arguments)
                reference=persist_capture(settings.storage/"financial-hub",packet)
                return {"status":"AVAILABLE","data":packet["raw_result"].get("structuredContent",{}),
                        "capture":reference}
            except FinancialHubMCPError as exc:
                return {"status":"UNAVAILABLE","reason":str(exc)[:300],"tool":tool}

        sections={}
        for statement in ("IS","BS","CF","ratios","forecasts"):
            sections[statement]=read("get_financials",{"view":"statements","instrumentId":instrument_id,
                "params":{"period":"FY","statement":statement,"fromYear":2015}})
        for view,args in (
            ("estimates",{"period":"FY"}), ("earnings",{}),
            ("segments",{"fromYear":2015}), ("analyst_targets",{}),
        ):
            sections[view]=read("get_financials",{"view":view,"instrumentId":instrument_id,"params":args})
        sections["pit_filing_facts"]=read("get_financials",{"view":"facts","ref":f"instrument:{instrument_id}",
            "params":{"periods":"FY","fromYear":2015,"toYear":now().year,
                      "metrics":["revenue","net_income"]}})

        # Provider dossier includes current profile, cash bridge, reported multiples,
        # point-in-time facts, expectations, corporate events, holders and news.
        sections["issuer_dossier"]=read("get_asset",{"view":"dossier","instrumentId":instrument_id,
            "blocks":["profile","fundamentals","facts","earnings","estimates","events","holders","news"],
            "fromYear":2015})
        sections["management"] = read("get_asset",{"view":"managers","instrumentId":instrument_id,
            "params":{"history":True}})
        sections["corporate_events"] = read("get_asset",{"view":"events","instrumentId":instrument_id,
            "params":{"from":"2015-01-01","pageSize":100}})
        sections["listings"] = read("get_asset",{"view":"listings","instrumentId":instrument_id,
            "params":{"pageSize":50}})

        entity_id=None
        targets=sections["analyst_targets"].get("data",{}).get("data",{})
        if isinstance(targets,dict) and isinstance(targets.get("data"),dict):
            targets=targets["data"]
        if isinstance(targets,dict):
            entity_id=targets.get("entityId")
        if entity_id:
            bond_pages=[]
            bond_count=0
            after=None
            for _ in range(20):
                params={"issuerEntityId":int(entity_id),"limit":5}
                if after: params["after"]=after
                page=read("get_rates_macro",{"kind":"bonds","params":params})
                bond_pages.append(page)
                bond_data=page.get("data",{}).get("data",{})
                if isinstance(bond_data,dict) and isinstance(bond_data.get("data"),dict):
                    bond_data=bond_data["data"]
                if isinstance(bond_data,dict):
                    bond_count+=len(bond_data.get("bonds",[]))
                after=bond_data.get("nextAfter") if isinstance(bond_data,dict) else None
                if page.get("status")!="AVAILABLE" or not after: break
            sections["issued_bonds"]={"status":"AVAILABLE" if bond_pages and all(x.get("status")=="AVAILABLE" for x in bond_pages) else "PARTIAL",
                "pages":bond_pages,"has_more":bool(after),"page_limit":20,
                "bond_count":bond_count}
            sections["issuer_documents"]=read("get_documents",{"kind":"entity_documents",
                "ref":f"entity:{entity_id}","params":{"limit":50}})
            sections["earnings_transcripts"]=read("get_documents",{"kind":"earnings_room",
                "ref":f"entity:{entity_id}","params":{"limit":20}})
        else:
            sections["issued_bonds"]={"status":"UNAVAILABLE","reason":"Financial Hub no devolvió entityId para enlazar bonos del emisor."}

        # Macro context is queried from the issuer's primary listing country only.
        listing_data=sections["listings"].get("data",{}).get("data",{})
        if isinstance(listing_data,dict): listing_data=listing_data.get("data",[])
        if isinstance(listing_data,list):
            primary=next((item for item in listing_data if item.get("isPrimary")),None)
        else:
            primary=None
        region=(primary or {}).get("venueCountry") or (primary or {}).get("country")
        macro={"region":region,"series":[]}
        if region:
            for topic in ("inflation","policy rate","GDP"):
                found=read("get_rates_macro",{"kind":"macro_series",
                    "params":{"q":topic,"region":region,"limit":8}})
                macro["series"].append({"topic":topic,**found})
                dataset=found.get("data",{}).get("data",{})
                if isinstance(dataset,dict) and isinstance(dataset.get("data"),dict):
                    dataset=dataset["data"]
                rows=dataset.get("series",[]) if isinstance(dataset,dict) else []
                if found.get("status")=="AVAILABLE" and rows:
                    series=rows[0]
                    macro.setdefault("observations",[]).append({"series":series,
                        **read("get_rates_macro",{"kind":"macro_observations","seriesId":series["seriesId"],
                            "params":{"from":"2021-01-01","limit":24}})})
        else:
            macro["status"]="UNAVAILABLE"
            macro["reason"]="No se pudo identificar la región macro desde el listado primario MCP."
        sections["macro_context"]=macro

        registry=capabilities().get("engines",{})
        model_status={name:{"inference_assets_ready":(registry.get(name) or {}).get("inference_assets_ready",False),
            "task_ready":(registry.get(name) or {}).get("task_ready"),"pending":(registry.get(name) or {}).get("pending"),
            "execution":"BLOCKED_UNTIL_MCP_PIPELINE_APPROVAL"} for name in ENGINES}
        from finding_alphas.research.financial_hub_mapper import map_annual_statements, FinancialHubMappingError
        try:
            mapped_financials=map_annual_statements(sections)
        except FinancialHubMappingError as exc:
            mapped_financials={"version":"financial-hub-annual-statements-1","status":"REJECTED",
                "reason":str(exc),"source_policy":"FINANCIAL_HUB_MCP_ONLY"}
        from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY
        def provider_gap(value):
            if isinstance(value,dict):
                if value.get("_truncated") or value.get("unavailable") or value.get("status") in {"UNAVAILABLE","PARTIAL"}:
                    return True
                return any(provider_gap(item) for item in value.values())
            if isinstance(value,list):
                return any(provider_gap(item) for item in value)
            return False
        has_gaps=any(provider_gap(section) for section in sections.values())
        return {"source_policy":"FINANCIAL_HUB_MCP_ONLY","instrument_id":instrument_id,
                "symbol":symbol,"sections":sections,"mapped_financials":mapped_financials,
                "engines":{"ready":sum(1 for x in model_status.values()
                    if x["inference_assets_ready"] and x["task_ready"] is not False),"total":len(ENGINES),
                    "items":model_status,"analysis_execution":"AVAILABLE" if MODEL_PIPELINE_READY else "BLOCKED"},
                "coverage_note":"Los paquetes completos se conservan sin limpieza. Financial Hub puede truncar bloques grandes; cada respuesta incluye su marca de truncado o disponibilidad.",
                "status":"PARTIAL_WITH_GAPS" if has_gaps else "AVAILABLE_WITH_SOURCE_TRACES",
                "provider_gaps_detected":has_gaps}

    @app.get("/api/research/{identifier}")
    def analysis(identifier: UUID):
        return saved(identifier)

    @app.get("/api/research/{identifier}/current-controls")
    def current_research_controls(identifier: UUID):
        from finding_alphas.research.security import snapshot_security
        from finding_alphas.portfolio.policy import evaluate,POLICY_VERSION
        snapshot = saved(identifier)
        identity = snapshot_security(snapshot)
        decision = evaluate(snapshot,services.ledger.filters())
        revaluation = None
        if snapshot.get("version") == "research-3.4.1-hub" and identity["common_equity_model_allowed"]:
            from finding_alphas.research.hub_thesis import revalue_archived
            revaluation = revalue_archived(snapshot)
        return dict(original_unchanged=True,stored_version=snapshot.get("version"),
                    revaluation=revaluation,
                    current_version=RESEARCH_VERSION,policy_version=POLICY_VERSION,at=now(),
                    security_blocked=not identity["common_equity_model_allowed"],
                    eligible_for_new_purchase=decision["eligible"],
                    blockers=[r["code"] for r in decision["reasons"]])

    @app.get("/api/research/{identifier}/history")
    def history(identifier: UUID):
        snapshot = saved(identifier)
        key = snapshot.get("history_ref")
        if not key:
            raise HTTPException(404,"El análisis no tiene histórico.")
        return {"items":services.history.read(key),"source":snapshot["market_series"]}

    @app.post("/api/research/{identifier}/evidence",status_code=202)
    def research_evidence(identifier:UUID):
        snapshot=saved(identifier)
        return services.queue.enqueue("research",dict(symbol=snapshot["symbol"],model=snapshot["hub_parameters"]),
            f"manual-evidence:{identifier}:{int(now().timestamp())//300}",priority=12)

    @app.get("/api/research/{identifier}/download/{kind}")
    def download(identifier: UUID,kind: Literal["json","xlsx","pdf"]):
        from finding_alphas.reporting.exports import excel
        snapshot = saved(identifier)
        filename = f"{snapshot['symbol']}-{str(identifier)[:8]}.{kind}"
        if kind=="pdf":
            if not services.reports.readable(identifier):
                services.reports.create(snapshot,services.ledger.filters())
            return FileResponse(services.reports.path(identifier),filename=filename,media_type="application/pdf")
        formats = {
            "json": ("application/json",lambda item:canonical(item).encode()),
            "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",excel),
        }
        mime, generator = formats[kind]
        return Response(generator(snapshot),media_type=mime,headers={"Content-Disposition":f'attachment; filename="{filename}"'})

    @app.get("/api/jobs/{identifier}/download/pdf")
    def price_report(identifier: UUID):
        from finding_alphas.reporting.store import partial_pdf
        job = services.queue.get(identifier)
        if not job or job["kind"]!="research" or job["state"]!="DONE" or (job.get("result") or {}).get("status")!="PRICE_ONLY":
            raise HTTPException(404,"No hay estudio parcial de precios para este trabajo.")
        try:
            content = partial_pdf(job["result"])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise HTTPException(409,"No se pudo verificar el histórico del informe parcial.") from exc
        return Response(content, media_type="application/pdf", headers={
            "Content-Disposition":f'attachment; filename="Precios-{identifier}.pdf"'})

    @app.get("/api/archive")
    def archive(q: Annotated[str,Query(max_length=80)]="",
                offset: Annotated[int,Query(ge=0,le=50000)]=0):
        rows = services.db.all("""
            SELECT id,kind,symbol,captured_at FROM legacy_analysis WHERE coalesce(symbol,'') ILIKE %s
            OR kind ILIKE %s ORDER BY captured_at DESC NULLS LAST,id LIMIT 41 OFFSET %s
        """,(f"%{q}%",f"%{q}%",offset))
        return {"items":rows[:40],"next_offset":offset+40 if len(rows)>40 else None}

    @app.get("/api/archive/{identifier}")
    def archive_item(identifier: str):
        if not re.fullmatch("[a-f0-9]{32}",identifier):
            raise HTTPException(404,"Archivo no encontrado.")
        row = services.db.one("SELECT * FROM legacy_analysis WHERE id=%s",(identifier,))
        if not row or not re.fullmatch(re.escape(identifier)+r"\.(json|pdf|xlsx|zip|ggb)",row["relative_path"]):
            raise HTTPException(404,"Archivo no encontrado.")
        directory = (settings.storage/"legacy").resolve()
        path = (directory/row["relative_path"]).resolve()
        if path.parent!=directory or not path.is_file() or sha256(path.read_bytes()).hexdigest()!=row["checksum"]:
            raise HTTPException(409,"El archivo anterior no supera la verificación de integridad.")
        filename = row["kind"].partition(":")[2] or f"{row['symbol'] or 'analisis'}-{identifier[:8]}{path.suffix}"
        return FileResponse(path,filename=filename)

    @app.get("/api/jobs/{identifier}")
    def job(identifier: UUID):
        result = services.queue.get(identifier)
        if not result:
            raise HTTPException(404,"Trabajo no encontrado.")
        return result

    @app.get("/api/activity")
    def activity(compact: bool = False):
        decisions = ("SELECT key,symbol,analysis_id,at,status,reasons,jsonb_build_object('strategy',evidence->'strategy') AS evidence "
                     if compact else "SELECT key,symbol,analysis_id,at,status,reasons,evidence ")
        return dict(
            jobs=services.db.all("""
                SELECT id,kind,state,created_at,due_at,attempts,error,payload->>'symbol' AS symbol,
                       payload->>'country' AS country FROM job ORDER BY created_at DESC LIMIT 60
            """),
            decisions=services.db.all(decisions + "FROM paper_decision ORDER BY at DESC LIMIT 45"),
            sources=source_connections(),
            coverage=services.db.all("SELECT value,updated_at FROM app_config WHERE key LIKE 'coverage:YAHOO:%' ORDER BY updated_at DESC"),
            at=now(),
        )

    @app.get("/api/sources")
    def source_connections():
        return services.db.all("""SELECT 'Financial Hub MCP' AS provider, max(as_of) AS last_ok_at
            FROM analysis WHERE snapshot->>'data_source_policy'='FINANCIAL_HUB_MCP_ONLY'""")

    @app.get("/api/portfolio")
    def portfolio():
        return services.ledger.state()

    @app.get("/api/portfolio/performance")
    def performance(days: int = Query(90, ge=7, le=365)):
        from finding_alphas.portfolio.performance import portfolio_performance
        return portfolio_performance(services.db,clock=now(),days=days)

    @app.get("/api/portfolio/scheduled-purchases")
    def scheduled_purchases():
        return services.db.all("""SELECT id,payload,state,created_at,due_at,attempts,result,error
            FROM job WHERE kind='paper_buy' ORDER BY created_at DESC LIMIT 50""")

    @app.get("/api/portfolio/purchase-listings")
    def portfolio_purchase_listings():
        from finding_alphas.portfolio.scheduled_purchases import purchase_listings
        rows = purchase_listings(now())
        instruments = {row["symbol"]:row["name"] for row in services.db.all(
            "SELECT symbol,name FROM instrument WHERE symbol=ANY(%s)",([row["symbol"] for row in rows],))}
        return [row | dict(name=instruments.get(row["symbol"],row["symbol"])) for row in rows]

    @app.get("/api/portfolio/autonomy")
    def hub_dashboard():
        from finding_alphas.portfolio.hub_simulation import CONTROL, KEY, empty_book
        db = services.db
        stamp = now()
        account = db.one("SELECT managed,write_authority,initial_cents FROM paper_account WHERE id=1")
        config = {row["key"]:row for row in db.all(
            "SELECT key,value,updated_at FROM app_config WHERE key=ANY(%s)",([KEY, CONTROL,"worker_heartbeat"],))}
        heartbeat = config.get("worker_heartbeat",{}).get("updated_at")
        stamp = now()
        run = db.one("""SELECT id,at,summary FROM manager_run WHERE summary->>'status'='MCP_REVIEW_ONLY'
                        ORDER BY at DESC,id DESC LIMIT 1""")
        decisions = db.all("""SELECT document FROM manager_decision WHERE run_id=%s
            ORDER BY (document #>> '{synthesis,conservative_ev}')::float DESC,symbol""",(run["id"],)) if run else []
        jobs = db.all("""SELECT id,payload->>'symbol' AS symbol,state,error,created_at,
                        result->>'status' AS result,result->>'reason' AS reason,
                        result #> '{external_engines,completed}' AS engines,
                        result #> '{synthesis,net_ev}' AS net_ev
                     FROM job WHERE kind='research' ORDER BY created_at DESC LIMIT 35""")
        learning = db.one("""SELECT count(*) AS models,
                        coalesce(sum((value #>> '{model,examples}')::bigint),0) AS examples,
                        coalesce(sum(jsonb_array_length(value #> '{model,losses}')),0) AS blocks,
                        max(value #>> '{model,through}') AS through,
                        count(*) FILTER (WHERE (value #>> '{model,weight}')::float>0) AS contributing
                      FROM app_config WHERE key LIKE %s""",("hub_learner:%",))
        monitoring = db.all("""SELECT DISTINCT ON (coalesce(a.symbol,j.payload->>'symbol'))
                      coalesce(a.symbol,j.payload->>'symbol') AS symbol,j.state,
                      j.result->>'status' AS status,j.result->>'close' AS close,j.created_at,
                      j.result->'examples' AS examples
                      FROM job j LEFT JOIN analysis a ON a.id::text=j.payload->>'analysis_id'
                      WHERE j.kind='hub_monitor' AND j.created_at>=now()-interval '48 hours'
                      ORDER BY coalesce(a.symbol,j.payload->>'symbol'),j.created_at DESC""")
        recovery = db.one("""SELECT count(*) FILTER (WHERE state IN ('QUEUED','RUNNING','RETRY')) AS pending,
                     count(*) FILTER (WHERE state='DONE' AND result->>'status'='COMPLETE') AS complete,
                     count(*) FILTER (WHERE state='DONE' AND result->>'status'='PRICE_ONLY') AS partial,
                     count(*) FILTER (WHERE state='FAILED') AS failed
                     FROM job WHERE key LIKE 'hub-recover:%' AND created_at>=now()-interval '24 hours'""")
        watches = db.all("""SELECT DISTINCT ON(payload->>'listing') payload->>'listing' AS listing,
                        state,created_at,result->>'close' AS close,result->>'status' AS status
                        FROM job WHERE kind='hub_monitor' AND payload ? 'listing'
                        AND created_at>=now()-interval '24 hours'
                        ORDER BY payload->>'listing',created_at DESC""")
        workload = db.one("""SELECT count(*) FILTER(WHERE state='RUNNING') AS running,
            count(*) FILTER(WHERE state IN ('QUEUED','RETRY')) AS waiting,
            count(*) FILTER(WHERE state='DONE' AND result->>'status' IN ('COMPLETE','PRICE_ONLY')) AS done
            FROM job WHERE kind='research' AND (state IN ('RUNNING','QUEUED','RETRY')
                OR created_at>=now()-interval '24 hours')""")
        scan = db.one("""SELECT updated_at,value->'leads' AS leads,value->'symbols' AS queued,
                          value->'errors' AS errors FROM app_config WHERE key='hub_style_discovery_v1'""")
        return dict(learning=learning,monitoring=monitoring,recovery=recovery,workload=workload,scan=scan,
                    watches={r["listing"]:r for r in watches},
                    next_watch=stamp.replace(minute=0,second=0,microsecond=0)+timedelta(hours=1),
                    active=bool(account and account["managed"] and config.get(CONTROL,{}).get("value",{}).get("active",True)),
                    writable=bool(account and account["write_authority"] and account["managed"] and settings.launch_authority),
                    worker=bool(heartbeat and timedelta(0)<=stamp-heartbeat<SCHEDULER_HEARTBEAT_MAX_AGE),
                    heartbeat=heartbeat,review=run,decisions=[r["document"] for r in decisions],jobs=jobs,
                    book=config.get(KEY,{}).get("value") or empty_book(account["initial_cents"] if account else 0),
                    next_scan=stamp.replace(hour=(stamp.hour//6)*6,minute=0,second=0,microsecond=0)+timedelta(hours=6))

    @app.post("/api/portfolio/autonomy")
    def hub_control(body: EnableRequest, request: Request):
        from finding_alphas.portfolio.hub_simulation import CONTROL
        authorize(request)
        with services.db.transaction() as conn:
            account=conn.execute("SELECT managed,write_authority FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
            if not (settings.launch_authority and account and account["managed"] and account["write_authority"]):
                raise HTTPException(409,"Esta cuenta no permite modificar el gestor.")
            conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                DO UPDATE SET value=excluded.value,updated_at=now()""",(CONTROL,Jsonb(dict(active=body.enabled))))
        if body.enabled:
            services.queue.enqueue("manage",{},priority=14,reuse_running=True)
        return dict(active=body.enabled)

    @app.get("/api/portfolio/manager")
    def manager(compact: bool = False, decisions_only: bool = False):
        from finding_alphas.portfolio.mandate import cash_readout,deployment_state,MAX_POSITION_WEIGHT,MAX_EQUITY_WEIGHT,REGION_LIMITS,STYLE_LIMITS
        from finding_alphas.portfolio.allocation import POLICY
        projection = ("jsonb_build_object('candidate_reviews',summary->'candidate_reviews',"
                      "'eligible_candidates',summary->'eligible_candidates', 'status',summary->'status',"
                      "'risk_controls',summary->'risk_controls',"
                      "'opportunity_flow',summary->'opportunity_flow',"
                      "'joint_allocation',jsonb_build_object('budget_cents',summary #> '{joint_allocation,budget_cents}',"
                      "'spend_cents',summary #> '{joint_allocation,spend_cents}'),"
                      "'portfolio_guard',jsonb_build_object('risk_stop',summary #> '{portfolio_guard,risk_stop}',"
                      "'buy_blocker',summary #> '{portfolio_guard,buy_blocker}',"
                      "'allocation_blocker',summary #> '{portfolio_guard,allocation_blocker}')) AS summary"
                      if compact else "summary")
        current = services.db.one(f"SELECT id,at,{projection} FROM manager_run ORDER BY at DESC,id DESC LIMIT 1")
        heartbeat = services.db.one("SELECT value,updated_at,clock_timestamp() AS db_now FROM app_config WHERE key='worker_heartbeat'")
        nav = portfolio_nav(services.db)
        symbols = sorted({lot["symbol"] for lot in nav["positions"]}) if nav else []
        instruments = {row["symbol"]:row for row in services.db.all(
            "SELECT symbol,name,country,exchange FROM instrument WHERE symbol=ANY(%s)",(symbols,)
        )} if symbols else {}
        positions = summarize_positions(nav,instruments) if nav else []
        stamp = now()
        review_job = services.db.one("""SELECT id,state,created_at,due_at,attempts,error FROM job
            WHERE kind='manage' AND (state IN ('QUEUED','RUNNING','RETRY') OR priority>=14)
            ORDER BY (state='RUNNING') DESC,(state IN ('QUEUED','RETRY')) DESC,created_at DESC,id DESC LIMIT 1""")
        scheduler_active = bool(heartbeat and timedelta(0) <= heartbeat["db_now"]-heartbeat["updated_at"] < SCHEDULER_HEARTBEAT_MAX_AGE)
        deployment = deployment_state(services.db,nav,stamp,initialize=False)
        overview = dict(current=current,heartbeat=heartbeat,scheduler_active=scheduler_active,review_job=review_job,nav=nav,positions=positions,at=stamp,
                        minimum_purchase_cents=MIN_PURCHASE_CENTS,
                        deployment=deployment,cash_analysis=cash_readout(nav,deployment,current),
                        limits=dict(max_position_weight=MAX_POSITION_WEIGHT,max_equity_weight=MAX_EQUITY_WEIGHT,
                                    regions=REGION_LIMITS,styles=STYLE_LIMITS,basis="TOTAL_NET_NAV"))
        if compact:
            deferred = services.db.one("""
                SELECT count(*) AS total,(array_agg(coalesce(document->>'settlement_reason',
                  document->'reasons'->>0) ORDER BY symbol))[1] AS reason
                FROM manager_decision WHERE run_id=%s AND status='DEFERRED'
            """,(current["id"] if current else None,))
            return overview | dict(deferred_count=deferred["total"],deferred_reason=deferred["reason"],
                                   decisions=[],jobs=[],history=[],sales=[])
        rows = services.db.all("""SELECT r.id,r.at,d.symbol,d.analysis_id,d.action,d.status,d.document-'execution' AS document
            FROM manager_decision d JOIN manager_run r ON r.id=d.run_id WHERE d.run_id=%s ORDER BY d.symbol
        """,(current["id"] if current else None,))
        purchase_plans = [row for row in rows if current["summary"].get("policy")==POLICY
            and row["action"] in {"BUY","OVERWEIGHT"} and row["status"]=="DEFERRED"
            and row["document"]["target_units"]>row["document"]["current_units"]]
        if decisions_only:
            previous_purchases = services.db.all("""SELECT * FROM (
                SELECT DISTINCT ON(d.symbol) r.id,r.at,d.symbol,d.analysis_id,d.action,d.status,d.document-'execution' AS document
                FROM manager_run r JOIN manager_decision d ON d.run_id=r.id
                WHERE r.at>=now()-interval '7 days' AND (r.at,r.id)<(%s,%s)
                    AND d.status='DEFERRED' AND d.action IN ('BUY','OVERWEIGHT')
                    AND NOT(d.symbol=ANY(%s))
                    AND NOT EXISTS(SELECT 1 FROM paper_event e WHERE e.symbol=d.symbol AND e.at>r.at AND e.kind IN ('BUY','SELL'))
                ORDER BY d.symbol,r.at DESC,r.id DESC
            ) previous ORDER BY at DESC,id DESC,symbol LIMIT 20""",
                (current["at"],current["id"],[row["symbol"] for row in purchase_plans])) if current else []
            return overview | dict(decisions=rows,purchase_plans=purchase_plans,previous_purchases=previous_purchases,
                                   jobs=[],history=[],sales=[])
        if current and len(rows)<85:
            rows += services.db.all("""SELECT r.id,r.at,d.symbol,d.analysis_id,d.action,d.status,d.document-'execution' AS document
                FROM manager_run r JOIN manager_decision d ON d.run_id=r.id WHERE (r.at,r.id)<(%s,%s)
                ORDER BY r.at DESC,r.id DESC,d.symbol LIMIT %s""",(current["at"],current["id"],85-len(rows)))
        history = services.db.all("""
            WITH sampled AS (
                SELECT at,document FROM paper_nav WHERE at>=now()-interval '30 days'
                  AND (document->>'complete')::boolean ORDER BY at DESC LIMIT 600
            )
            SELECT at,(document->>'net_nav_cents')::bigint AS nav_cents,
                   (document->>'drawdown')::double precision AS drawdown FROM sampled ORDER BY at
        """)
        jobs = services.db.all("""
            SELECT id,kind,state,created_at,due_at,attempts,error,payload->>'symbol' AS symbol,
                   payload->>'units' AS units
            FROM job WHERE kind IN ('manage','paper','sell','mark','mark_batch') AND state IN ('QUEUED','RUNNING','RETRY')
            ORDER BY priority DESC,due_at,created_at
        """)
        sales = services.db.all(f"""SELECT *,{TRADE_CASH_SQL} AS cash_amount_cents
            FROM paper_event WHERE kind='SELL' ORDER BY at DESC,id DESC LIMIT 50""")
        research_jobs = services.db.all("""
            SELECT j.id,j.state,j.priority,j.created_at,j.due_at,j.attempts,j.error,
                j.payload->>'symbol' AS symbol,j.payload->>'reason' AS reason,i.name,
                j.payload->>'selection_lane' AS selection_lane,j.payload->>'selection_sector' AS selection_sector,
                j.payload->'research_priority' AS research_priority,
                count(*) FILTER(WHERE j.state='QUEUED') OVER() AS queued_total,
                count(*) FILTER(WHERE j.state='RUNNING') OVER() AS running_total,
                count(*) FILTER(WHERE j.state='RETRY') OVER() AS retry_total
            FROM job j LEFT JOIN instrument i ON i.symbol=j.payload->>'symbol'
            WHERE j.kind='research' AND j.state IN ('QUEUED','RUNNING','RETRY')
            ORDER BY (j.state='RUNNING') DESC,j.priority DESC,j.due_at,j.created_at,j.id LIMIT 60
        """)
        research_active = ([dict(state=state,count=research_jobs[0][key]) for state,key in
            [('QUEUED','queued_total'),('RUNNING','running_total'),('RETRY','retry_total')]]
            if research_jobs else [])
        research_active = [row for row in research_active if row['count']]
        for rank,row in enumerate(research_jobs,1):
            for key in ('queued_total','running_total','retry_total'):
                row.pop(key)
            row["queue_rank"] = rank
        pending_by_symbol = {job["symbol"]:job for job in research_jobs}
        shortlist = []
        if current:
            for candidate in current["summary"].get("screening",[]):
                job = pending_by_symbol.get(candidate["symbol"])
                shortlist.append(candidate | {"research_job_id":job["id"] if job else None,
                                               "research_state":job["state"] if job else None})
        research_totals = services.db.all("""SELECT state,count(*) AS count FROM job
            WHERE kind='research' AND created_at>=now()-interval '24 hours' GROUP BY state""")
        latest_research = services.db.all("""SELECT symbol,as_of,snapshot->>'status' AS status,
            snapshot->'valuation'->>'reason' AS reason,snapshot->>'version' AS version
            FROM (SELECT symbol,as_of,snapshot,id FROM analysis ORDER BY as_of DESC,id DESC LIMIT 8) recent
            ORDER BY as_of DESC,id DESC""")
        return overview | dict(decisions=rows,history=history,jobs=jobs,sales=sales,purchase_plans=purchase_plans,
                    research_pipeline=dict(jobs=research_jobs,totals=research_totals,active=research_active,recent=latest_research,
                                           shortlist=shortlist,refill_cadence_seconds=60,model_version=RESEARCH_VERSION))

    @app.get("/api/portfolio/manager/decisions")
    def manager_decisions(before: UUID, q: str = Query("",max_length=100),
                          status: Literal["DEFERRED","EXECUTED","OBSERVED"] | None = None,
                          offset: int = Query(0,ge=0), limit: int = Query(25,ge=1,le=100)):
        rows = services.db.all("""SELECT r.id,r.at,d.symbol,d.analysis_id,d.action,d.status,d.document-'execution' AS document
            FROM manager_run r JOIN manager_decision d ON d.run_id=r.id
            WHERE (r.at,r.id)<(SELECT at,id FROM manager_run WHERE id=%s)
            AND (%s::text IS NULL OR d.status=%s)
            AND (%s='' OR strpos(lower(d.symbol||' '||coalesce(d.document->>'name','')),lower(%s))>0)
            ORDER BY r.at DESC,r.id DESC,d.symbol LIMIT %s OFFSET %s
        """,(before,status,status,q,q,limit+1,offset))
        return dict(rows=rows[:limit],has_more=len(rows)>limit)

    @app.get("/api/portfolio/manager/saved")
    def saved_decisions():
        return services.db.all("""SELECT r.id,r.at,d.symbol,d.analysis_id,d.action,d.status,d.document-'execution' AS document
            FROM app_config c JOIN manager_decision d ON d.run_id=(c.value->>'run')::uuid AND d.symbol=c.value->>'symbol'
            JOIN manager_run r ON r.id=d.run_id WHERE c.key LIKE 'manager_saved:%%'
            ORDER BY c.updated_at DESC,c.key""")

    @app.post("/api/portfolio/manager/saved/{run}/{symbol}")
    def save_decision(run: UUID, symbol: str, request: Request, saved: bool = True):
        from finding_alphas.db import Jsonb
        authorize(request)
        key = f"manager_saved:{run}:{symbol}"
        if not saved:
            services.db.execute("DELETE FROM app_config WHERE key=%s",(key,))
        elif not services.db.execute("""INSERT INTO app_config(key,value)
                SELECT %s,%s FROM manager_decision WHERE run_id=%s AND symbol=%s
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""",(key,Jsonb(dict(run=str(run),symbol=symbol)),run,symbol)):
            raise HTTPException(404,"Decisión no encontrada.")
        return dict(saved=saved)

    @app.get("/api/portfolio/evaluation")
    def manager_evaluation(cached: bool = False):
        if cached:
            return screen_metrics(services.db, EVALUATION_KEY)
        from finding_alphas.research.outcomes import evaluate_archive
        return evaluate_archive(services.db)

    @app.get("/api/portfolio/learning")
    def manager_learning():
        from finding_alphas.portfolio.experience import learning_readout
        return learning_readout(services.db,services.ledger.filters(),clock=now())

    @app.get("/api/portfolio/manager/audit")
    def manager_audit():
        """Show a fail-visible cascade from source integrity through learning."""
        from finding_alphas.adapters.financial_models import ENGINES,capabilities
        from finding_alphas.portfolio.experience import learning_readout
        from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY
        from finding_alphas.research.math_approval import review_snapshot
        from finding_alphas.research.math_benchmarks import run_math_benchmarks

        raw_pipeline=financial_hub_pipeline_status()
        math_benchmarks=run_math_benchmarks()
        snapshots=services.db.all("""SELECT id,symbol,as_of,snapshot FROM analysis
            ORDER BY as_of DESC,created_at DESC LIMIT 50""")
        mathematical=[]
        failed_checks={}
        for row in snapshots:
            review=review_snapshot(row["snapshot"])
            mathematical.append({"id":str(row["id"]),"symbol":row["symbol"],"as_of":row["as_of"].isoformat(),
                                 "status":review["status"],"failures":review["failures"],
                                 "missing_traces":review["missing_traces"]})
            for check in review["checks"]:
                if check["status"]!="PASS":
                    failed_checks[check["code"]]=failed_checks.get(check["code"],0)+1
        jobs=services.db.all("""SELECT id,kind,state,attempts,error,created_at FROM job
            WHERE state IN ('FAILED','RETRY') ORDER BY created_at DESC LIMIT 50""")
        decisions=services.db.all("""SELECT d.symbol,d.status,d.action,r.at
            FROM manager_decision d JOIN manager_run r ON r.id=d.run_id
            ORDER BY r.at DESC LIMIT 100""")
        account=services.db.one("""SELECT a.enabled,a.managed,a.write_authority,a.cash_cents,a.initial_cents,
            (SELECT count(*) FROM paper_lot) AS open_positions,
            (SELECT count(*) FROM job WHERE kind IN ('paper_buy','sell','manage')
                AND state IN ('QUEUED','RUNNING','RETRY')) AS pending_orders
            FROM paper_account a WHERE id=1""") or {}
        registry=capabilities()
        engines=registry.get("engines",{})
        ready_models=[name for name in ENGINES if (engines.get(name) or {}).get("inference_assets_ready")
                      and (engines.get(name) or {}).get("task_ready") is not False]
        model_status={name:{"ready":name in ready_models,
                            "inference_assets_ready":(engines.get(name) or {}).get("inference_assets_ready",False),
                            "task_ready":(engines.get(name) or {}).get("task_ready"),
                            "pending":(engines.get(name) or {}).get("pending")}
                      for name in ENGINES}
        learning=learning_readout(services.db,services.ledger.filters(),clock=now())
        outcome=services.db.all("""SELECT horizon,count(*) AS outcomes,
            count(*) FILTER(WHERE document->>'status'='DESCRIPTIVE_MATURE_OUTCOME') AS matured
            FROM trade_outcome GROUP BY horizon ORDER BY horizon""")
        nonpass_math=sum(count for count in failed_checks.values())
        cascade=[
            {"stage":"source","status":"PASS" if raw_pipeline["model_pipeline_ready"] else "BLOCKED",
             "detail":raw_pipeline["research_state"]},
            {"stage":"mathematical_self_tests","status":math_benchmarks["status"],
             "detail":"Referencias numéricas deterministas"},
            {"stage":"external_model_assets","status":"PASS" if len(ready_models)==len(ENGINES) else "INCOMPLETE",
             "detail":f"{len(ready_models)}/{len(ENGINES)} motores externos listos"},
            {"stage":"analysis_approval","status":"PASS" if mathematical and nonpass_math==0 else "REJECTED",
             "detail":f"{len(mathematical)} análisis revisados; {nonpass_math} controles sin aprobar"},
            {"stage":"manager","status":"BLOCKED" if not MODEL_PIPELINE_READY or not account.get("enabled") else "ACTIVE",
             "detail":f"habilitado={bool(account.get('enabled'))}; posiciones abiertas={account.get('open_positions',0)}"},
            {"stage":"learning","status":"PASS" if any(track["status"]=="ACTIVE" for track in learning["tracks"]) else "AWAITING_VALIDATION",
             "detail":"Solo se aplican cohortes con validación cronológica y evidencia madura"},
        ]
        reset_ready=(not account.get("open_positions") and not account.get("pending_orders")
                     and MODEL_PIPELINE_READY and len(ready_models)==len(ENGINES))
        return {"as_of":now().isoformat(),"source_policy":raw_pipeline["source_policy"],
            "cascade":cascade,"math_benchmarks":math_benchmarks,
            "calculation_engines":{"status":"READY" if len(ready_models)==len(ENGINES) else "INCOMPLETE",
                "ready":len(ready_models),"total":len(ENGINES),"coverage_percent":100*len(ready_models)/max(1,len(ENGINES)),
                "engines":model_status,"resource_policy":registry.get("resource_policy")},
            "mathematical_approval":{"status":"APPROVED" if mathematical and nonpass_math==0 else "REJECTED",
                "analyses_reviewed":len(mathematical),"failed_checks":failed_checks,
                "recent":mathematical[:10]},
            "manager":{"enabled":bool(account.get("enabled")),"managed":bool(account.get("managed")),
                "write_authority":bool(account.get("write_authority")),"open_positions":account.get("open_positions",0),
                "pending_orders":account.get("pending_orders",0),"recent_decisions":decisions,"failed_jobs":jobs},
            "learning":learning,"outcomes":outcome,
            "fresh_start":{"can_start_empty_cycle":reset_ready,
                "recommendation":"READY_FOR_NEW_EMPTY_CYCLE" if reset_ready else "DO_NOT_RESET_OR_LIQUIDATE_AUTOMATICALLY",
                "open_positions":account.get("open_positions",0),"pending_orders":account.get("pending_orders",0),
                "preserve_history":True,"requires_verified_source_pipeline":True}}

    @app.get("/api/portfolio/quant-research")
    def quant_research_state():
        from finding_alphas.research.autonomy import LAB_KEY
        from finding_alphas.research.cross_section import MODEL_KEY
        from finding_alphas.research.neural_refresh import KEY as NEURAL_KEY
        docs={row["key"]:row["value"] for row in services.db.all(
            "SELECT key,value FROM app_config WHERE key=ANY(%s)",([LAB_KEY,MODEL_KEY,NEURAL_KEY],))}
        fitted=docs.get(MODEL_KEY)
        trials=services.db.all("""SELECT value FROM app_config WHERE key LIKE 'quant_trial:%%'
            ORDER BY updated_at DESC,key LIMIT 100""")
        return dict(report=docs.get(LAB_KEY),trials=[r["value"] for r in trials],neural_refresh=docs.get(NEURAL_KEY),
                    cross_section={k:v for k,v in fitted.items() if k!="model"} if fitted else None)

    @app.post("/api/portfolio/quant-research")
    def queue_quant_research():
        return services.queue.enqueue("quant_research",{},f"manual-quant-research:{int(now().timestamp())//60}",priority=7)

    @app.get("/api/portfolio/quant-research/download")
    def quant_research_download():
        return JSONResponse(jsonable_encoder(quant_research_state()),headers={
            "Content-Disposition":'attachment; filename="quant-research.json"'})

    @app.get("/api/portfolio/quant-mode")
    def quant_mode_state(neural: bool | None = None):
        from finding_alphas.research.quant_mode import NUMERICAL_MODE_KEY,QUANT_MODE_KEY
        docs={r["key"]:r["value"] for r in services.db.all(
            "SELECT key,value FROM app_config WHERE key=ANY(%s)",([QUANT_MODE_KEY,NUMERICAL_MODE_KEY],))}
        full,numerical=docs.get(QUANT_MODE_KEY),docs.get(NUMERICAL_MODE_KEY)
        if full and (full["methods"].get("DQN") or {}).get("status")=="NEURAL_RESEARCH_NOT_REQUESTED":
            numerical,full=numerical or full,None
        report=full if neural else numerical if neural is False else full or numerical
        return dict(report=report,profiles=dict(full=bool(full),numerical=bool(numerical)))

    @app.post("/api/portfolio/quant-mode")
    def queue_quant_mode(body:QuantModeRequest):
        return services.queue.enqueue("quant_mode",body.model_dump(),
            f"manual-quant-mode:{int(body.neural)}:{int(now().timestamp())//300}",priority=7)

    @app.get("/api/portfolio/quant-mode/download")
    def quant_mode_download(neural: bool | None = None):
        return JSONResponse(jsonable_encoder(quant_mode_state(neural)),headers={
            "Content-Disposition":'attachment; filename="quant-mode.json"'})

    @app.get("/api/portfolio/trade-journal")
    def trade_journal(limit:int=Query(50,ge=1,le=200)):
        from finding_alphas.research.alphas import digest
        rows=services.db.all("SELECT j.*,e.payload AS source_payload FROM trade_journal j JOIN paper_event e ON e.id=j.event_id ORDER BY j.at DESC,j.event_id DESC LIMIT %s",(limit,))
        outcomes=services.db.all("""SELECT DISTINCT ON (event_id,horizon) event_id,horizon,document FROM trade_outcome
            WHERE event_id=ANY(%s) ORDER BY event_id,horizon,version DESC""",([r["event_id"] for r in rows],))
        for row in rows:
            source=row.pop("source_payload")
            from finding_alphas.portfolio.decision_labels import transaction_action
            row["display_action"]=row["document"].get("action_type") or transaction_action(source,row["side"])
            row["integrity_verified"]=digest(row["document"])==row["document_sha256"] and digest(source)==row["document"]["source_event_sha256"]
            row["outcomes"]=[o["document"] for o in outcomes if o["event_id"]==row["event_id"]]
        from finding_alphas.portfolio.learning import MODEL_KEY
        learning=services.db.one("SELECT value FROM app_config WHERE key=%s",(MODEL_KEY,))
        value=learning["value"] if learning else {}
        experience=services.db.one("SELECT value FROM app_config WHERE key='trade_learning:current'")
        executed=experience["value"] if experience else {}
        sales=services.db.one("SELECT value FROM app_config WHERE key='sale_learning:current'")
        sale_model=sales["value"] if sales else {}
        return dict(trades=rows,learning=dict(status=value.get("status","NOT_CALIBRATED"),validated_cohorts=len(value.get("models",{})),
            executed_status=executed.get("status","NO_VALIDATED_EXECUTED_TRADE_MODEL"),executed_models=len(executed.get("models",{})),
            executed_input_trades=executed.get("input_trades",0),sale_models=len(sale_model.get("models",{})),
            sale_input_trades=sale_model.get("input_sales",0)))

    @app.get("/api/portfolio/trade-journal/download")
    def trade_journal_download():
        rows=services.db.all("SELECT * FROM trade_journal ORDER BY at,event_id")
        return JSONResponse(jsonable_encoder(dict(trades=rows,outcomes=services.db.all("SELECT * FROM trade_outcome ORDER BY observed_at"))),headers={
            "Content-Disposition":'attachment; filename="registro-compras-ventas.json"'})

    @app.get("/api/portfolio/trade-journal/report")
    def trade_journal_report(event_id:str=Query(min_length=1,max_length=300)):
        from finding_alphas.portfolio.journal import report_document
        doc=report_document(services.db,event_id)
        if not doc:raise HTTPException(404,"Expediente no encontrado")
        from finding_alphas.reporting.decision_report import decision_report
        return Response(decision_report(doc),media_type="application/pdf",headers={"Content-Disposition":'attachment; filename="memoria-operacion.pdf"'})

    @app.get("/api/portfolio/notifications")
    def trade_notifications():
        rows=services.db.all("""SELECT n.id,n.event_id,n.read_at,n.created_at,j.document FROM trade_notification n
            JOIN trade_journal j USING(event_id) WHERE n.channel='IN_APP' ORDER BY n.created_at DESC,n.id LIMIT 60""")
        unread=services.db.one("SELECT count(*) AS n FROM trade_notification WHERE channel='IN_APP' AND read_at IS NULL")["n"]
        delivery=services.db.all("SELECT state,count(*) AS n FROM trade_notification WHERE channel='EMAIL' GROUP BY state")
        return dict(notifications=rows,unread=unread,email_delivery=delivery)

    from .schemas import NotificationReadRequest,EmailNotificationSettings

    @app.post("/api/portfolio/notifications/read")
    def read_notifications(body:NotificationReadRequest,request:Request):
        authorize(request)
        return dict(updated=services.db.execute("UPDATE trade_notification SET read_at=coalesce(read_at,now()) WHERE id=ANY(%s) AND channel='IN_APP'",(body.ids,)))

    @app.get("/api/portfolio/email-notifications")
    def email_notification_settings():
        from finding_alphas.portfolio.email_alerts import public_settings
        return public_settings()

    @app.post("/api/portfolio/email-notifications")
    def save_email_notification_settings(body:EmailNotificationSettings,request:Request):
        authorize(request)
        if not settings.launch_authority:raise HTTPException(409,"Configura el correo en la instancia activa del gestor")
        from finding_alphas.portfolio.email_alerts import save_settings
        try:return save_settings(body.model_dump())
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @app.post("/api/portfolio/email-notifications/check")
    def check_email_notification_settings(request:Request):
        authorize(request)
        if not settings.launch_authority:raise HTTPException(409,"Usa la instancia activa del gestor")
        from finding_alphas.portfolio.email_alerts import check_connection
        try:return check_connection()
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @app.post("/api/portfolio/email-notifications/activate")
    def activate_email_notification_settings(body:EmailNotificationSettings,request:Request):
        authorize(request)
        if not settings.launch_authority:raise HTTPException(409,"Usa la instancia activa del gestor")
        from finding_alphas.portfolio.email_alerts import activate_settings
        try:return activate_settings(body.model_dump())
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @app.get("/api/portfolio/deep-research")
    def deep_research_state():
        row=services.db.one("SELECT value FROM app_config WHERE key='deep_research:current'")
        return dict(report=row["value"] if row else None)

    @app.post("/api/portfolio/deep-research",status_code=202)
    def deep_research_run():
        return services.queue.enqueue("deep_research",{},f"manual-deep-research:{int(now().timestamp())//300}",priority=6)

    @app.get("/api/portfolio/world-validation")
    def world_validation_state():
        row=services.db.one("SELECT value FROM app_config WHERE key='world_validation:current'")
        return dict(report=row["value"] if row else None)

    @app.get("/api/portfolio/quant-integrations")
    def quant_integrations_state():
        from finding_alphas.adapters.quant_integrations import integration_capabilities
        row=services.db.one("SELECT value FROM app_config WHERE key='quant_integrations:current'")
        return dict(report=row["value"] if row else None,capabilities=integration_capabilities())

    @app.get("/api/portfolio/quant-integrations/replay/{identifier}.csv")
    def quant_replay_download(identifier: str):
        from finding_alphas.research.external_replay import replay_csv
        from finding_alphas.research.integrations import REPLAY_PREFIX
        if not re.fullmatch(r"[0-9a-f]{64}",identifier):
            raise HTTPException(404,"Reproducción no encontrada.")
        row = services.db.one("SELECT value FROM app_config WHERE key=%s",(REPLAY_PREFIX+identifier,))
        if not row:
            raise HTTPException(404,"Reproducción no encontrada.")
        return Response(replay_csv(row["value"]),media_type="text/csv",
                        headers={"Content-Disposition":f'attachment; filename="replay-{identifier[:12]}.csv"'})

    @app.post("/api/portfolio/quant-integrations",status_code=202)
    def quant_integrations_run(body: QuantIntegrationsRequest):
        from finding_alphas.research.alphas import digest
        return services.queue.enqueue("quant_integrations",body.model_dump(),
            f"quant-integrations:{digest(body.model_dump())}:{int(now().timestamp())//300}",priority=5)

    @app.get("/api/portfolio/quant-suite")
    def quant_suite_state():
        with services.db.transaction() as conn:
            row=conn.execute("SELECT value FROM app_config WHERE key=%s",(QUANT_SUITE_KEY,)).fetchone()
            if not row:
                return dict(started_at=None,jobs=[])
            run=row["value"]
            jobs=conn.execute("""SELECT id,kind,state,result,error,due_at FROM job
                WHERE id=ANY(%s::uuid[]) ORDER BY array_position(%s::uuid[],id)""",
                (run["job_ids"],run["job_ids"])).fetchall()
            return dict(started_at=run["started_at"],jobs=jobs)

    @app.post("/api/portfolio/quant-suite",status_code=202)
    def queue_quant_suite(body: QuantIntegrationsRequest):
        steps = {
            "quant_mode": {"neural":True},
            "alpha_pipeline": {"budget":128,"graph":True},
            "quant_integrations": body.model_dump() | {"finrl":True},
            "financial_models": FinancialModelsRequest().model_dump(),
            "neural_refresh": {},
            "quant_research": {},
        }
        with services.db.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",(QUANT_SUITE_KEY,))
            previous=conn.execute("SELECT value FROM app_config WHERE key=%s",(QUANT_SUITE_KEY,)).fetchone()
            if previous and conn.execute("""SELECT 1 FROM job WHERE id=ANY(%s::uuid[])
                    AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1""",(previous["value"]["job_ids"],)).fetchone():
                return previous["value"]
            suite=str(uuid4())
            jobs=[services.queue.enqueue(kind,payload,f"quant-suite:{suite}:{kind}",connection=conn,priority=7)
                  for kind,payload in steps.items()]
            run=dict(started_at=now().isoformat(),job_ids=[str(job["id"]) for job in jobs])
            conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                DO UPDATE SET value=excluded.value,updated_at=now()""",(QUANT_SUITE_KEY,Jsonb(run)))
            return run

    @app.get("/api/portfolio/orderbook-coverage")
    def orderbook_coverage():
        from finding_alphas.market_data.depth import coverage
        return coverage()

    @app.get("/api/portfolio/financial-models")
    def financial_models_state():
        from finding_alphas.adapters.financial_models import ENGINES,capabilities
        from finding_alphas.research.financial_models import ENGINE_KEY
        row=services.db.one("SELECT value FROM app_config WHERE key='financial_models:current'")
        results=services.db.all("SELECT key,value FROM app_config WHERE key=ANY(%s)",([ENGINE_KEY+e for e in ENGINES],))
        return dict(report=row["value"] if row else None,capabilities=capabilities(),
                    latest_by_engine={r["key"].removeprefix(ENGINE_KEY):r["value"] for r in results})

    @app.post("/api/portfolio/financial-models",status_code=202)
    def financial_models_run(body:FinancialModelsRequest):
        from finding_alphas.research.alphas import digest
        return services.queue.enqueue("financial_models",body.model_dump(),
            f"financial-models:{digest(body.model_dump())}:{int(now().timestamp())//300}",priority=7)

    @app.get("/api/portfolio/alpha-pipeline")
    def alpha_pipeline_state():
        row=services.db.one("SELECT value FROM app_config WHERE key='alpha_pipeline:current'")
        return dict(report=row["value"] if row else None)

    @app.post("/api/portfolio/alpha-pipeline")
    def queue_alpha_pipeline(body:AlphaPipelineRequest):
        return services.queue.enqueue("alpha_pipeline",body.model_dump(),
            f"alpha-pipeline:{body.budget}:{int(body.graph)}:{int(now().timestamp())//300}",priority=7)

    @app.get("/api/portfolio/alpha-pipeline/download")
    def alpha_pipeline_download():
        return JSONResponse(jsonable_encoder(alpha_pipeline_state()),headers={
            "Content-Disposition":'attachment; filename="alpha-pipeline.json"'})

    @app.get("/api/portfolio/evaluation/download")
    def manager_evaluation_download():
        return JSONResponse(jsonable_encoder(manager_evaluation()),
            headers={"Content-Disposition":'attachment; filename="manager-evaluation.json"'})

    @app.get("/api/portfolio/closed-positions")
    def portfolio_closed_positions():
        return closed_positions(services.db)

    def open_position(symbol, *, export=False, include_closed=False):
        try:
            symbol = symbol_key(symbol)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        document = position_document(services.db,symbol,export=export,include_closed=include_closed)
        if document is None:
            raise HTTPException(404,"La posición ya no está abierta.")
        return document

    @app.get("/api/portfolio/positions/{symbol}")
    def portfolio_position(symbol: str, include_closed: bool = False):
        return open_position(symbol,include_closed=include_closed)

    @app.get("/api/portfolio/positions/{symbol}/download")
    def portfolio_position_download(symbol: str, include_closed: bool = False):
        report = open_position(symbol,export=True,include_closed=include_closed)
        name = report["position"]["symbol"]
        return Response(canonical(jsonable_encoder(report)),media_type="application/json",
                        headers={"Content-Disposition":f'attachment; filename="posicion-{name}.json"'})

    @app.get("/api/portfolio/manager/runs/{identifier}/download")
    def manager_run(identifier: UUID):
        report = services.db.one("SELECT id,at,summary FROM manager_run WHERE id=%s",(identifier,))
        if not report:
            raise HTTPException(404,"Revisión no encontrada.")
        report["decisions"] = services.db.all("""
            SELECT symbol,analysis_id,action,status,document FROM manager_decision WHERE run_id=%s ORDER BY symbol
        """,(identifier,))
        return Response(
            canonical(jsonable_encoder(report)),media_type="application/json",
            headers={"Content-Disposition":f'attachment; filename="cartera-revision-{identifier}.json"'},
        )

    @app.get("/api/portfolio/nav/download")
    def nav_download():
        rows = services.db.all("""
            SELECT at,document FROM paper_nav WHERE at>=now()-interval '90 days' ORDER BY at DESC LIMIT 30000
        """)
        output = StringIO()
        writer = csv.writer(output)
        columns = ("cash_cents","reserved_cents","dividend_receivables_cents","net_nav_cents","observed_holdings_cents",
                   "realized_cents","unrealized_cents","drawdown","complete","oldest_quote")
        writer.writerow(("at",*columns))
        for row in reversed(rows):
            writer.writerow([row["at"].isoformat(),*(row["document"].get(key) for key in columns)])
        return Response(output.getvalue(),media_type="text/csv",
                        headers={"Content-Disposition":'attachment; filename="valor-cartera-eur.csv"'})

    @app.get("/api/portfolio/policy")
    def policy():
        return services.ledger.filters()

    @app.get("/api/portfolio/adaptive-policy")
    def adaptive_policy():
        from finding_alphas.portfolio.adaptive_policy import VERSION,BANDS
        filters=services.ledger.filters()
        return dict(version=VERSION,enabled=filters.get("adaptive_thresholds",True),bands=BANDS,
            trade_count_used=False,validation="EXPERT_BANDS_PENDING_LONG_HISTORICAL_VALIDATION")

    @app.get("/api/portfolio/strategies")
    def strategies():
        return STRATEGIES

    @app.post("/api/portfolio/settings")
    def settings_route(body: EnableRequest,request: Request):
        authorize(request)
        if body.enabled:
            from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY
            if not MODEL_PIPELINE_READY:
                raise HTTPException(409,"Gestor bloqueado: falta completar y aprobar el pipeline Financial Hub MCP exclusivo.")
        try:
            result = services.ledger.configure(body.enabled)
            if body.enabled:
                account = services.db.one("SELECT managed FROM paper_account WHERE id=1")
                if account["managed"]:
                    services.queue.enqueue("manage",{},priority=14)
            return result
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc

    def authorize(request):
        if settings.admin_token and not compare_digest(request.headers.get("x-alphas-token",""),settings.admin_token):
            raise HTTPException(403,"Falta autorización para cambiar el gestor.")

    @app.get("/api/portfolio/corporate-actions")
    def corporate_actions():
        return dict(pending=services.db.all("SELECT key,value FROM app_config WHERE key LIKE 'actions:%%' AND value->>'status'='PENDING_RECONCILIATION'"),
                    receivables=services.db.all("""SELECT a.* FROM paper_event a WHERE a.kind='DIVIDEND_ACCRUAL'
                        AND NOT EXISTS (SELECT 1 FROM paper_event p WHERE p.id='PAY:'||a.id) ORDER BY a.at DESC"""))

    @app.post("/api/portfolio/dividend-payment")
    def dividend_payment(body: DividendPayment,request: Request):
        from finding_alphas.portfolio.actions import pay_dividend
        authorize(request)
        if not settings.launch_authority:
            raise HTTPException(409,"Esta instancia está en solo lectura.")
        try:
            with services.db.transaction() as conn:
                return pay_dividend(conn,body.accrual_id,body.payment_at,body.gross_eur_cents,str(body.source))
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc

    @app.post("/api/portfolio/manager/review",status_code=202)
    def review(request: Request):
        authorize(request)
        return services.queue.enqueue("manage",{},f"manual-review:{uuid4()}",priority=14,reuse_running=True)

    @app.post("/api/portfolio/marks/refresh",status_code=202)
    def refresh_marks(request: Request):
        authorize(request)
        return services.queue.enqueue("mark_batch",{},priority=14)

    @app.post("/api/portfolio/exit",status_code=202)
    def exit_order(body: PaperExit,request: Request):
        authorize(request)
        account = services.ledger.state()["account"]
        if not account or not account["effective_authority"]:
            raise HTTPException(409,"El libro está en solo lectura.")
        reference = f"sale:{body.request_id}"
        payload = dict(symbol=body.symbol,units=body.units)
        queued = services.queue.enqueue("sell",payload,reference,priority=15)
        if queued["payload"]!=payload:
            raise HTTPException(409,"Identificador reutilizado para otra salida.")
        return {"id":queued["id"],"state":queued["state"]}

    @app.post("/api/portfolio/scheduled-purchases",status_code=202)
    def place_scheduled_purchase(body: PaperScheduledBuy,request: Request):
        from finding_alphas.portfolio.scheduled_purchases import schedule_purchase
        authorize(request)
        try:
            return schedule_purchase(services.db,services.queue,**body.model_dump())
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc

    @app.post("/api/backtest",status_code=202)
    def backtest(body: ReplayRequest):
        if body.top_n>len(body.symbols):
            raise HTTPException(422,"La selección supera el número de instrumentos.")
        return services.queue.enqueue("backtest",body.model_dump(),priority=10)

    @app.post("/api/matrix",status_code=202)
    def matrix_route(body: MatrixRequest):
        if len(body.weights)!=len(body.symbols) or abs(sum(body.weights)-1)>1e-7 or min(body.weights)<0:
            raise HTTPException(422,"Los pesos deben ser no negativos y sumar 100%.")
        return services.queue.enqueue("matrix",body.model_dump(),priority=10)

    @app.post("/api/warrant")
    def warrant_route(body: WarrantRequest):
        try:
            return warrant(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

    from .brain import register
    register(app,services,authorize,price_audit)

    if (settings.frontend/"assets").is_dir():
        app.mount("/assets",StaticFiles(directory=settings.frontend/"assets"),name="assets")

    @app.get("/")
    def index():
        path = settings.frontend/"index.html"
        if not path.is_file():
            return JSONResponse({"detail":"Falta compilar la interfaz."},status_code=503)
        return FileResponse(path,headers={"Cache-Control":"no-cache"})

    @app.get("/screener")
    def screener_page():
        return RedirectResponse("/#screener")

    return app
