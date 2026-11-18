"""FastAPI backend for pipeline execution, artifacts and DCF valuation."""

from __future__ import annotations

import json
import re
import base64
import os
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.gzip import GZipMiddleware

from api.pipeline_jobs import PipelineJobManager
from api.schemas import ExtractPayload, JobResponse, PipelineRunRequest, PipelineRunResponse, model_to_dict
from main import run_pipeline
from utils.platform import utc_now
from valuation.engine import value_model
from valuation.extractor import assumptions_from_mapping

REPORT_DIR = Path("reports") / "pipeline_run"
TIMESTAMP_RE = re.compile(r"^[0-9]{8}_[0-9]{6}(?:_[a-f0-9]{8})?$")

job_manager = PipelineJobManager()
_LAST_VALUATION: dict[str, Any] = {}
_LAST_LOCK = Lock()


def create_app() -> FastAPI:
    from utils.runtime_identity import build_id
    runtime_build=build_id()
    app = FastAPI(
        title="Finding Alphas API",
        version="2.0.0",
        docs_url=None,redoc_url=None,
        description="Research pipeline runner, artifact index and DCF valuation API.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8517","http://localhost:8517"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(GZipMiddleware,minimum_size=1000,compresslevel=4)
    from api.request_limits import RequestBodyLimitMiddleware
    app.add_middleware(RequestBodyLimitMiddleware,max_bytes=2_000_000)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])
    from api.desktop_idle import DesktopActivity,start as start_idle_exit
    import os
    activity=DesktopActivity(max(30,int(os.environ.get('FINDING_ALPHAS_DESKTOP_IDLE_SECONDS','180'))))
    @app.post('/desk/session/heartbeat')
    def desktop_heartbeat():return {'status':'ok'}
    @app.middleware("http")
    async def local_security(request: Request, call_next):
        if request.method in {"POST","PUT","PATCH","DELETE"}:
            origin=request.headers.get("origin")
            if origin and origin.rstrip("/")!=str(request.base_url).rstrip("/"):
                return JSONResponse(status_code=403,content={"detail":"Origen externo no autorizado"})
            if request.headers.get("sec-fetch-site")=="cross-site":
                return JSONResponse(status_code=403,content={"detail":"Solicitud cross-site rechazada"})
        activity.enter(request.url.path)
        try:response=await call_next(request)
        finally:activity.leave()
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        if "Content-Security-Policy" not in response.headers:
            response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
        return response
    from api.layer_analysis import router as analysis_router
    app.include_router(analysis_router)
    from api.company_research import router as company_router
    app.include_router(company_router)
    from api.desktop import router as terminal_router
    app.include_router(terminal_router)
    from api.instrument_lab import router as instrument_router
    app.include_router(instrument_router)
    from api.paper_manager import router as paper_router
    app.include_router(paper_router)
    from api.paper_watch import resume as resume_paper_watch
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def paper_lifespan(_app):
        def busy():
            from api.desktop import JOBS as desktop_jobs
            from api.discovery_jobs import JOBS as discovery_jobs
            return (any(j.get('status') in {'running','queued'} for jobs in (desktop_jobs,discovery_jobs) for j in list(jobs.values()))
                    or any(j.status in {'running','queued'} for j in job_manager.list()))
        idle_stop=start_idle_exit(activity,busy)
        resume_paper_watch()
        from api.paper_autonomy import resume as resume_autonomy
        resume_autonomy()
        try:yield
        finally:
            idle_stop.set()
            from api.paper_watch import STOP
            STOP.set()
            from api.paper_autonomy import STOP as autonomy_stop
            autonomy_stop.set()
    app.router.lifespan_context=paper_lifespan
    web_dir=Path(__file__).resolve().parents[1]/"web"
    web_dir.mkdir(exist_ok=True)
    app.mount("/web",StaticFiles(directory=web_dir),name="terminal-assets")

    @app.get("/docs",include_in_schema=False)
    def api_documentation():
        response=get_swagger_ui_html(openapi_url="/openapi.json",title="Finding Alphas API")
        scripts=re.findall(r"<script>(.*?)</script>",response.body.decode(),re.S)
        hashes=" ".join("'sha256-"+base64.b64encode(sha256(s.encode()).digest()).decode()+"'" for s in scripts)
        # The optional Swagger documentation uses its standard vendor CDN. The
        # terminal itself and Plotly remain local, with the stricter default CSP.
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self' https://cdn.jsdelivr.net "+hashes+"; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
        return response

    @app.get("/assets/plotly.min.js")
    def plotly_library():
        from plotly.offline import get_plotlyjs
        return Response(get_plotlyjs(),media_type="application/javascript",headers={"Cache-Control":"public, max-age=86400"})

    # index.html uses /assets for CSS/JavaScript. Keep the explicit Plotly
    # endpoint before this mount and /web as a compatibility path.
    app.mount("/assets",StaticFiles(directory=web_dir),name="terminal-public-assets")

    @app.exception_handler(ValueError)
    async def value_error_handler(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Unexpected backend error", "error": str(exc)},
        )

    @app.get("/")
    def root():
        page=web_dir/"index.html"
        if page.exists():
            html=page.read_text(encoding="utf-8")
            # A new runtime must not reuse previously cached 404s or an older
            # JavaScript bundle with a newer backend.
            html=re.sub(r'((?:src|href)=")(/assets/[^"?]+)(")',
                lambda m:m[1]+m[2]+"?v="+runtime_build+m[3],html)
            return HTMLResponse(html,headers={"Cache-Control":"no-store"})
        return {"service": "Finding Alphas API", "docs": "/docs", "health": "/health"}

    @app.get("/health")
    def health() -> dict[str, Any]:
        latest = _latest_summary_path()
        from api.desktop import JOBS,LOCK
        with LOCK:
            active=sum(item.get("status") in {"queued","running"} for item in JOBS.values())
        return {
            "status": "ok",
            "service": "finding-alphas",
            "interface":"terminal-2",
            "pid":os.getpid(),
            "build":runtime_build,
            "active_analyses":active,
            "workspace":str(Path(__file__).resolve().parents[1]),
            "time": utc_now().isoformat(),
            "latest_run": latest.stem.replace("summary_", "") if latest else None,
            "jobs": {"total": len(job_manager.list())},
        }

    @app.post("/api/pipeline/run", response_model=PipelineRunResponse)
    def run_pipeline_sync(request: PipelineRunRequest) -> dict[str, Any]:
        result = run_pipeline(**model_to_dict(request), verbose=False)
        return {"status": "ok", "result": result}

    @app.post("/api/pipeline/jobs", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
    def create_pipeline_job(request: PipelineRunRequest) -> dict[str, Any]:
        return job_manager.submit(request).as_dict()

    @app.get("/api/pipeline/jobs", response_model=list[JobResponse])
    def list_pipeline_jobs() -> list[dict[str, Any]]:
        return [job.as_dict() for job in job_manager.list()]

    @app.get("/api/pipeline/jobs/{job_id}", response_model=JobResponse)
    def get_pipeline_job(job_id: str) -> dict[str, Any]:
        job = job_manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return job.as_dict()

    @app.get("/api/runs")
    def list_runs(limit: int = 20, compact: bool = True) -> dict[str, Any]:
        paths = _summary_paths()[: max(1, min(limit, 100))]
        summaries = [_load_summary(path) for path in paths]
        if compact:
            summaries = [_compact_summary(item) for item in summaries]
        return {"status": "ok", "runs": summaries}

    @app.get("/api/runs/latest")
    def latest_run() -> dict[str, Any]:
        path = _latest_summary_path()
        if path is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No pipeline runs found")
        return {"status": "ok", "result": _load_summary(path)}

    @app.get("/api/runs/{timestamp}")
    def get_run(timestamp: str) -> dict[str, Any]:
        if not TIMESTAMP_RE.match(timestamp):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid run timestamp")
        path = REPORT_DIR / f"summary_{timestamp}.json"
        if not path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        return {"status": "ok", "result": _load_summary(path)}

    @app.post("/api/valuation/ingest")
    def ingest(payload: ExtractPayload) -> dict[str, Any]:
        model = assumptions_from_mapping(model_to_dict(payload))
        result = value_model(model)
        with _LAST_LOCK:
            _LAST_VALUATION["assumptions"] = model
            _LAST_VALUATION["price"] = result.target_price
            _LAST_VALUATION["ticker"] = model.ticker
        return {
            "ticker": model.ticker,
            "company": model.company,
            "target_price": result.target_price,
            "ev": result.ev,
            "wacc": result.wacc,
            "flags": result.flags,
        }

    @app.get("/api/valuation/last")
    def last_valuation() -> dict[str, Any]:
        with _LAST_LOCK:
            if not _LAST_VALUATION:
                return {"status": "empty"}
            return {
                "status": "ok",
                "ticker": _LAST_VALUATION.get("ticker"),
                "target_price": _LAST_VALUATION.get("price"),
            }

    @app.get("/api/valuation/excel")
    def excel() -> Response:
        from valuation.excel_export import build_dcf_workbook

        with _LAST_LOCK:
            assumptions = _LAST_VALUATION.get("assumptions")
        if assumptions is None:
            from valuation.models import DCFAssumptions

            assumptions = DCFAssumptions()
        data = build_dcf_workbook(value_model(assumptions))
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=DCF_profesional.xlsx"},
        )

    return app


def _summary_paths() -> list[Path]:
    if not REPORT_DIR.exists():
        return []
    return sorted(REPORT_DIR.glob("summary_*.json"), key=lambda path: path.stat().st_mtime, reverse=True)


def _latest_summary_path() -> Path | None:
    paths = _summary_paths()
    return paths[0] if paths else None


def _load_summary(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Invalid summary JSON: {path}") from exc


def _compact_summary(summary: dict[str, Any]) -> dict[str, Any]:
    backtest = dict(summary.get("backtest") or {})
    backtest.pop("daily_returns", None)
    backtest.pop("daily_dates", None)
    return {
        "timestamp": summary.get("timestamp"),
        "run_id": summary.get("run_id",summary.get("timestamp")),
        "symbols": summary.get("symbols"),
        "start_date": summary.get("start_date"),
        "end_date": summary.get("end_date"),
        "provider": summary.get("provider"),
        "data_source": summary.get("data_source"),
        "rows": summary.get("rows"),
        "panel_rows": summary.get("panel_rows"),
        "decay": summary.get("decay"),
        "backtest": backtest,
        "portfolio": summary.get("portfolio"),
        "artifacts": summary.get("artifacts"),
    }


app = create_app()
