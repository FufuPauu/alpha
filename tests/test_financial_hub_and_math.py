"""Public data provenance, independent math mutation checks and UI workflows."""
from pathlib import Path
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from zipfile import ZipFile
import numpy as np
import pytest

from config.valuation import ValuationConfig
from data.financial_hub import FinancialHubClient,public_records,allowed_url,compare_snapshot
from data.warrant_service import analyze_warrant
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm
from financial_core.warrants import WarrantContract,binomial_price
from financial_core.dcf_sampling import DcfSampler
from layers.contracts import LayerResult
from valuation.demo import demo_context
from valuation.pipeline import analyze
from valuation.input_loader import context_from_payload
from validation.math_cascade import equity_checks,warrant_checks
from validation.predictive_quality import predictive_quality


def html_snapshot(view):
    flight='a:'+json.dumps(["$","$L1",None,{"initialStockView":view}])+"\n"
    return '<html><script>self.__next_f.push('+json.dumps([1,flight])+')</script></html>'


def hub_view():
    return dict(identity=dict(symbol="TEST",isin="US88025U1097",currency="USD",listingId=1),
                quote=dict(price=100.,asOf=datetime.now(timezone.utc).isoformat()),listings=[dict(listingId=1,mic="XNAS")])


def test_public_adapter_reads_only_public_payload_and_caches(tmp_path):
    calls=[]
    class Session:
        def get(self,url,**kwargs):
            calls.append(url)
            return type("Response",(),dict(status_code=200,content=html_snapshot(hub_view()).encode()))()
    c=FinancialHubClient(tmp_path,Session())
    url="https://financial-hub.es/stock/US88025U1097?listingId=1"
    a=c.stock(url)
    b=c.stock(url)
    assert a["status"]==b["status"]=="OK" and a["price"]==100.
    assert len(calls)==1
    assert public_records('<script>throw new Error("do not execute");</script>')=={}


@pytest.mark.parametrize("url",["https://financial-hub.es.evil.com/stock/US88025U1097","https://financial-hub.es/api/private","http://financial-hub.es/","https://financial-hub.es/stock/US88025U1097?token=secret"])
def test_adapter_rejects_private_or_foreign_endpoints(url):
    with pytest.raises(ValueError):allowed_url(url)


@pytest.mark.parametrize("mutation",["currency","market","old","future"])
def test_quote_disagreement_is_not_compared_with_incompatible_inputs(mutation):
    now=datetime.now(timezone.utc)
    yahoo=dict(price=100.,currency="USD",quote_metadata=dict(quote_time=now.timestamp(),exchange="NMS"))
    hub=dict(status="OK",source="public",identity=dict(symbol="TEST"),listing=dict(mic="XNAS"),currency="USD",price=110.,quote_time=now.isoformat())
    assert compare_snapshot(yahoo,hub,"TEST",now=now)["status"]=="REVIEW"
    if mutation=="currency":hub["currency"]="EUR"
    elif mutation=="market":hub["listing"]["mic"]="XNYS"
    elif mutation=="old":hub["quote_time"]=(now-timedelta(hours=2)).isoformat()
    else:hub["quote_time"]=(now+timedelta(hours=2)).isoformat()
    assert compare_snapshot(yahoo,hub,"TEST",now=now)["status"]=="NOT_COMPARABLE"


def test_nonflat_tree_matches_european_closed_form():
    curve=DiscountCurve.from_zero_rates([.5,1.],[.01,.06],"EUR")
    expected=bsm(100,100,1,.2,curve,kind="put")["price"]
    actual=binomial_price(100,100,1,.2,curve,kind="put",american=False,steps=1500)
    assert actual==pytest.approx(expected,abs=.005)


def test_american_iv_at_immediate_exercise_is_unidentified():
    r=analyze_warrant(WarrantContract(120,1,10,kind="put",exercise_style="american"),spot=100,volatility=.05,zero_rate=.3,bid=2,ask=2)
    assert r["result"]["implied_volatility"] is None
    assert r["validation_status"]=="REVIEW_REQUIRED"


@pytest.mark.parametrize("style",["european","american"])
def test_warrant_homogeneity_and_cascade_detects_corruption(style):
    c=WarrantContract(100,1,10,exercise_style=style)
    i=dict(spot=100.,volatility=.25,zero_rate=.03,dividend_yield=.01,bid=None,ask=None,quantity=100)
    a=analyze_warrant(c,**i)
    b=analyze_warrant(replace(c,strike=1000),**dict(i,spot=1000.))
    assert b["result"]["theoretical_price"]==pytest.approx(10*a["result"]["theoretical_price"],rel=1e-10)
    assert b["result"]["delta_per_warrant"]==pytest.approx(a["result"]["delta_per_warrant"],rel=1e-10)
    a["result"]["theoretical_price"]=-1
    checks=warrant_checks(c,a["inputs"],a["result"],DiscountCurve.flat(.03,"EUR"))
    assert any(v["status"]=="FAIL" for v in checks)


def test_incremental_mc_does_not_restart_draws_and_respects_batch_limit():
    ctx=demo_context(ValuationConfig(simulations=100,mc_batch_size=128,mc_distribution="student_t"))
    result=analyze(ctx)
    ctx.results={int(k):LayerResult(**v) for k,v in result["layers"].items()}
    sampler=DcfSampler(ctx)
    first=sampler.draw(256)
    second=sampler.draw(256)
    assert sampler.drawn==512 and sampler.max_batch==128
    assert not np.array_equal(first,second)
    repeat=DcfSampler(ctx)
    assert first==pytest.approx(repeat.draw(256))
    assert np.isfinite(second).all()


def test_equity_cascade_detects_changed_bear_cashflow():
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    ctx=context_from_payload(result)
    ctx.results={int(k):LayerResult(**v) for k,v in result["layers"].items()}
    assert not any(v["status"]=="FAIL" for v in equity_checks(ctx))
    ctx.results[2].metrics["scenarios"]["bear"]["fcff"][0]+=100.
    checks=equity_checks(ctx)
    assert any(v["check"]=="M-03 FCFF bear" and v["status"]=="FAIL" for v in checks)


def test_prediction_without_skill_cannot_be_qualified():
    rng=np.random.default_rng(7)
    actual=rng.normal(.01,.1,240)
    bad=predictive_quality(actual,np.full(240,1.),np.zeros(240),block_length=5)
    good=predictive_quality(actual,actual,np.zeros(240),block_length=5)
    overlapped=predictive_quality(actual,actual,np.zeros(240),block_length=40)
    assert bad["status"]=="NO_SKILL_DEMONSTRATED"
    assert good["status"]=="OOS_CANDIDATE"
    assert overlapped["status"]=="INSUFFICIENT_INDEPENDENT_BLOCKS"


def test_export_gate_rejects_formula_errors():
    from reports.export_checks import validate_xlsx
    output=BytesIO()
    with ZipFile(output,"w") as z:
        z.writestr("xl/workbook.xml",'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="Inputs"/></sheets></workbook>')
        z.writestr("xl/worksheets/sheet1.xml",'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row><c r="B2" t="e"><v>#REF!</v></c></row></sheetData></worksheet>')
    with pytest.raises(ValueError,match="cacheado"):validate_xlsx(output.getvalue(),["Inputs"])


def test_market_ui_routes_to_the_selected_stock(monkeypatch):
    from dashboard.markets_page import market_snapshot
    from streamlit.testing.v1 import AppTest
    source="https://financial-hub.es/stock/ES0113900J37?listingId=230423"
    fake=dict(status="OK",retrieved_at=datetime.now(timezone.utc).isoformat(),indices=[dict(name="IBEX",p=100.,chg=1.)],stocks=[dict(name="Santander",ticker="SAN",region="ES",isin="ES0113900J37",currency="EUR",price=10.,change_pct=1.,weekly_return=.01,volume=100.,date="2026-11-12",source=source)],agenda={"items":[]},note="Fixture")
    monkeypatch.setattr(FinancialHubClient,"home",lambda self:fake)
    market_snapshot.clear()
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"),default_timeout=45).run()
    app.sidebar.radio[0].set_value("Mercados").run()
    assert not app.exception and len(app.tabs)==4
    next(b for b in app.button if b.label=="Analizar esta acción").click().run()
    assert not app.exception and app.sidebar.radio[0].value=="Acciones"
    assert app.text_input(key="equity_ticker").value=="SAN.MC"
    assert app.text_input(key="equity_hub_url").value==source
    market_snapshot.clear()
