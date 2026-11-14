"""Versioned API for the same analysis used by the UI; no filesystem path input."""
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response
from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.input_loader import context_from_payload
from valuation.pipeline import analyze
from valuation.serialization import dumps

router = APIRouter(prefix="/api/v1/analysis", tags=["Shared financial analysis"])


def _result(payload):
    if len(dumps(payload).encode("utf-8")) > 10_000_000:
        raise HTTPException(413, "Analysis payload exceeds 10MB")
    try:
        context = demo_context(ValuationConfig(**payload.get("config", {}))) if payload.get("demo") is True else context_from_payload(payload)
        return analyze(context)
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("")
def create_analysis(payload: dict = Body(...)):
    return _result(payload)


@router.get("/example")
def example_snapshot():
    from valuation.serialization import jsonable
    ctx = demo_context()
    return jsonable(dict(assumptions=ctx.assumptions, config=ctx.config, data=ctx.data,
                         mode=ctx.mode, source=ctx.source, observed_at=ctx.observed_at, data_quality=ctx.data_quality))


@router.post("/pdf")
def report_pdf(payload: dict = Body(...)):
    from reports.pdf_report import build_layer_report
    return Response(build_layer_report(_result(payload)), media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=Finding_Alphas_report.pdf"})


@router.post("/excel")
def report_excel(payload: dict = Body(...)):
    from reports.excel_report import build_layer_workbook
    return Response(build_layer_workbook(_result(payload)), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=Finding_Alphas_analysis.xlsx"})
