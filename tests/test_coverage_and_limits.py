"""Failures must not be labeled complete; byte limits apply to actual streams."""
import asyncio
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient
from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.pipeline import analyze
from validation.analysis_coverage import apply_coverage
from api.request_limits import RequestBodyLimitMiddleware


def baseline():return analyze(demo_context(ValuationConfig(simulations=100)))


def test_coverage_skipped_optional_is_distinct_from_failed_fundamental():
    result=baseline()
    result["layers"]["7"].update(status="SKIPPED",warnings=["Faltan observaciones independientes"])
    apply_coverage(result)
    assert result["status"]=="COMPLETE"
    assert result["coverage"]["status"]=="CORE_CALCULATED_WITH_GAPS"
    assert result["coverage"]["calculated_layers"]==8
    result=baseline()
    result["layers"]["2"].update(status="ERROR",warnings=["Terminal inválido"])
    apply_coverage(result)
    assert result["status"]=="PARTIAL"
    assert result["final"]["target_price"] is None and result["final"]["rating"]=="UNRATED"
    assert result["diagnostic_final"]["target_price"] is not None


def test_failed_math_and_stale_quote_gate_target_and_exports(monkeypatch,tmp_path):
    import api.desktop as desk
    from api.app import create_app
    monkeypatch.setattr(desk,"CACHE",tmp_path)
    blocked=baseline();blocked["checkpoints"].append(dict(check="Corrupted bridge",status="FAIL",detail="bad"))
    apply_coverage(blocked)
    assert blocked["status"]=="BLOCKED"
    assert blocked["final"]["upside"] is None and not blocked["final"]["actionable"]
    identifier=desk.persist(blocked,"equity")
    with TestClient(create_app()) as client:
        assert client.get(f"/desk/analyses/{identifier}/geogebra3d").status_code==422
        assert client.get(f"/desk/analyses/{identifier}/pdf").status_code==422
        excel=client.get(f"/desk/analyses/{identifier}/excel")
        assert excel.status_code==200
        with ZipFile(BytesIO(excel.content)) as archive:
            book=archive.read("xl/workbook.xml")
            assert b"Controles" in book and b"Estados_reportados" in book
            assert b"DCF" not in book
    stale=baseline();stale["snapshot"]["data"]["quote_quality"]={"status":"STALE"}
    apply_coverage(stale)
    assert stale["status"]=="PARTIAL" and stale["final"]["upside"] is None


def test_streamed_body_limit_rejects_oversize_without_parsing():
    async def scenario(chunks,headers,limit):
        emitted=[];called=False
        async def app(scope,receive,send):
            nonlocal called
            called=True
            while (await receive()).get("more_body"):pass
            await send({"type":"http.response.start","status":204,"headers":[]})
            await send({"type":"http.response.body","body":b""})
        messages=iter([dict(type="http.request",body=c,more_body=i<len(chunks)-1) for i,c in enumerate(chunks)])
        async def receive():return next(messages)
        async def send(message):emitted.append(message)
        await RequestBodyLimitMiddleware(app,limit)({"type":"http","method":"POST","headers":headers},receive,send)
        return called,emitted[0]["status"]
    # No Content-Length and a false Content-Length must both respect bytes received.
    for headers in ([],[(b"content-length",b"1")]):
        assert asyncio.run(scenario([b"abc",b"def"],headers,5))==(False,413)
    assert asyncio.run(scenario([b"abc",b"de"],[],5))==(True,204)
    assert asyncio.run(scenario([b"x"],[(b"content-length",b"-1")],5))==(False,400)
