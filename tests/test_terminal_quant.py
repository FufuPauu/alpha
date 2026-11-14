"""Numerical portfolio identities, export parity and local-service boundaries."""
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import json
from time import sleep
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import numpy as np
import pandas as pd
import pytest

from config.valuation import ValuationConfig
from financial_core.matrix_analytics import evaluate_matrix
from reports.geogebra_export import build_geogebra,dcf_expression,build_matrix_geogebra
from reports.quant_workbook import build_matrix_workbook
from valuation.demo import demo_context
from valuation.models import DiscountConvention
from valuation.pipeline import analyze


def histories():
    rng=np.random.default_rng(321)
    dates=pd.bdate_range(end=pd.Timestamp.now(tz="UTC").normalize()-pd.Timedelta(days=1),periods=600)
    common=rng.normal(0,.01,len(dates))
    data={}
    for t,beta in [("AAA",.7),("BBB",1.3),("CCC",-.4)]:
        values=100*np.exp(np.cumsum(beta*common+rng.normal(.0001,.008,len(dates))))
        data[t]=[dict(date=d.date().isoformat(),close=float(p)) for d,p in zip(dates,values)]
    return data


def test_matrix_complete_alignment_psd_and_euler_identity():
    data=histories()
    del data["BBB"][100:103]
    r=evaluate_matrix(data,[.2,.5,.3],currencies={t:"USD" for t in data})
    assert r["observations"]==596
    cov=np.asarray(r["covariance"])
    assert np.linalg.eigvalsh(cov).min()>0
    assert r["portfolio"]["annualized_volatility"]==pytest.approx(np.sqrt(np.array([.2,.5,.3])@cov@np.array([.2,.5,.3])))
    assert sum(r["portfolio"]["risk_contributions"])==pytest.approx(r["portfolio"]["annualized_volatility"])
    assert all(p["weights"] and abs(sum(p["weights"])-1)<1e-7 for p in r["frontier"])
    assert all(c["status"]=="PASS" for c in r["checks"])
    raw=np.asarray(r["sample_covariance"])
    # Recompute from joined PRICE endpoints, rather than different return intervals.
    joined=pd.concat([pd.Series({p['date']:p['close'] for p in rows},name=t) for t,rows in data.items()],axis=1,join="inner").sort_index()
    assert np.allclose(raw,joined.pct_change(fill_method=None).dropna().cov().to_numpy()*252)
    assert build_matrix_workbook(r).startswith(b"PK")
    for dimension in (2,3):
        with ZipFile(BytesIO(build_matrix_geogebra(r,dimension))) as archive:
            m=json.loads(archive.read("FindingAlphas_provenance.json"))
            precision=np.asarray(m["precision_percent"])
            daily=np.asarray(m["covariance_daily"])
            ev,vec=np.linalg.eigh(daily)
            point=vec[:,-1]*np.sqrt(ev[-1])*100
            assert point@precision@point==pytest.approx(1,rel=1e-12)
            ET.fromstring(archive.read("geogebra.xml"))


def test_matrix_never_aggregates_untranslated_currencies():
    data=histories();r=evaluate_matrix(data,currencies={"AAA":"USD","BBB":"EUR","CCC":"USD"})
    assert r["status"]=="LOCAL_CURRENCY_ONLY" and r["portfolio"] is None and r["frontier"]==[]
    with pytest.raises(ValueError):evaluate_matrix(data,[.5,.5,.5])
    data["AAA"][200]["close"]*=10
    with pytest.raises(ValueError,match="split"):evaluate_matrix(data)


@pytest.mark.parametrize("convention",list(DiscountConvention))
def test_geogebra_fcff_expression_matches_engine_with_nol_and_nonop(convention):
    ctx=demo_context(ValuationConfig(simulations=100))
    ctx.assumptions=replace(ctx.assumptions,discount=convention,nol_balance=200.,non_operating_assets=75.)
    result=analyze(ctx)
    expr=dcf_expression(result).replace("^","**")
    metrics=result["layers"]["2"]["metrics"]
    # Only the internally generated expression is evaluated, never user text.
    assert eval(expr,{"__builtins__":{}},{"x":metrics["wacc"],"y":metrics["g_terminal"]})==pytest.approx(metrics["base_price"],rel=1e-12)
    for dimension in (2,3):
        with ZipFile(BytesIO(build_geogebra(result,dimension))) as archive:
            root=ET.fromstring(archive.read("geogebra.xml"))
            assert root.find("scripting").get("disabled")=="true"
            assert root.find("construction/expression").get("label")=="f"
            manifest=json.loads(archive.read("FindingAlphas_provenance.json"))
            assert manifest["snapshot_sha256"]==result["reproducibility"]["snapshot_sha256"]
            assert manifest["dimension"]==dimension


def test_terminal_jobs_download_same_snapshot_and_reject_external_origin(monkeypatch,tmp_path):
    import api.desktop as desk
    from api.app import create_app
    import data.research_service
    ctx=demo_context(ValuationConfig(simulations=100))
    dates=pd.bdate_range(end="2026-11-01",periods=300)
    ctx.data["price_history"]=[dict(date=d.date().isoformat(),close=100+np.sin(i/5)+i*.01) for i,d in enumerate(dates)]
    monkeypatch.setattr(desk,"CACHE",tmp_path)
    monkeypatch.setattr(data.research_service,"company_context",lambda *a,**k:ctx)
    with TestClient(create_app()) as client:
        assert client.get("/").status_code==200
        assert client.get("/health").json()["interface"]=="terminal-2"
        assert client.get("/health",headers={"Host":"evil.example"}).status_code==400
        assert client.post("/desk/analyses",json={"ticker":"AAPL"},headers={"Origin":"https://evil.example"}).status_code==403
        assert client.post("/desk/analyses",json={"ticker":"../../secret"}).status_code==422
        submitted=client.post("/desk/analyses",json={"ticker":"AAPL","simulations":100}).json()
        for _ in range(200):
            job=client.get("/desk/jobs/"+submitted["id"]).json()
            if job["status"] in {"complete","error"}:break
            sleep(.03)
        assert job["status"]=="complete",job
        r=client.get(job["result_url"]).json()
        assert r["quant"]["status"]=="OK"
        raw=client.get(r["downloads"]["json"])
        assert raw.json()["reproducibility"]==r["reproducibility"]
        assert client.get(r["downloads"]["excel"]).content.startswith(b"PK")
        assert client.get(r["downloads"]["geogebra3d"]).content.startswith(b"PK")
        assert client.get("/desk/analyses/..%2F..%2Fsecret").status_code==404
        path=tmp_path/(submitted["id"]+".json")
        path.write_bytes(path.read_bytes()+b" ")
        assert client.get(job["result_url"]).status_code==409


def test_warrant_terminal_uses_common_engine_and_export(monkeypatch,tmp_path):
    import api.desktop as desk
    from api.app import create_app
    monkeypatch.setattr(desk,"CACHE",tmp_path)
    with TestClient(create_app()) as client:
        response=client.post("/desk/warrants",json=dict(contract=dict(strike=100,time_years=.75,parity=10),spot=95,volatility=.3,quantity=10))
        assert response.status_code==200,response.text
        r=response.json()
        assert all(c["status"]!="FAIL" for c in r["checks"])
        assert client.get(r["downloads"]["excel"]).content.startswith(b"PK")
        assert client.get(r["downloads"]["json"]).json()["result"]==r["result"]
        bad=client.post("/desk/warrants",json=dict(contract=dict(strike=100,time_years=1,parity=10,product_type="turbo"),spot=95,volatility=.3))
        assert bad.status_code==422
        dated=client.post("/desk/warrants",json=dict(contract=dict(strike=100,time_years=1,parity=10),spot=95,volatility=.3,
            expiry="2027-06-15",expiry_time_utc="09:45"))
        assert dated.status_code==200,dated.text
        assert dated.json()["payoff"]["expiry_time_utc"]=="09:45"
        expiry=datetime(2027,6,15,9,45,tzinfo=timezone.utc)
        expected=(expiry-datetime.now(timezone.utc)).total_seconds()/(365*86400)
        assert dated.json()["contract"]["time_years"]==pytest.approx(expected,abs=1/365/86400)
