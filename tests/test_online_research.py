"""Independent contract, accounting, filing-date and live-workbook regression checks."""
from pathlib import Path
from datetime import date
from dataclasses import replace
from io import BytesIO
import json
import math
import openpyxl
import numpy as np
import pytest
from config.valuation import ValuationConfig
from data.free_sources import normalize_companyfacts
from financial_core.accounting import financial_diagnostics
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm
from financial_core.warrants import WarrantContract,binomial_price
from financial_core.valuation import fcff
from reports.company_workbook import build_company_workbook
from subjectivity.analyst_bot import generate_review
from subjectivity.analyst_bot import validate_review,evidence_for
from valuation.demo import demo_context
from valuation.pipeline import analyze
from valuation.engine import value_model
from valuation.models import DCFAssumptions,DiscountConvention
from valuation.models import apply_scenario,Scenario


def test_warrant_parity_scales_price_and_greeks():
    curve=DiscountCurve.flat(.03,"EUR")
    c=WarrantContract(100,1,10)
    r=c.value(100,.2,curve,bid=.8,ask=1.,quantity=100)
    option=bsm(100,100,1,.2,curve)
    assert r["theoretical_price"] == pytest.approx(option["price"]/10)
    assert r["delta_per_warrant"] == pytest.approx(option["delta"]/10)
    assert r["maximum_long_loss"]==100
    assert r["expiry_break_even_underlying"]==pytest.approx(109.)


def test_warrant_iv_and_rejections():
    curve=DiscountCurve.flat(.03,"EUR")
    contract=WarrantContract(100,1,10)
    quote=contract.value(100,.25,curve)["theoretical_price"]
    assert contract.value(100,.25,curve,bid=quote,ask=quote)["implied_volatility"]==pytest.approx(.25,abs=1e-7)
    with pytest.raises(ValueError):WarrantContract(100,1,0)
    with pytest.raises(ValueError):WarrantContract(100,1,10,product_type="turbo")
    with pytest.raises(ValueError):contract.value(100,.2,DiscountCurve.flat(.03,"USD"))
    with pytest.raises(ValueError):contract.value(100,.2,curve,bid=2,ask=1)


def test_american_tree_and_european_benchmark():
    curve=DiscountCurve.flat(.05,"EUR")
    euro=bsm(100,100,1,.2,curve,kind="put")["price"]
    assert binomial_price(100,100,1,.2,curve,kind="put",american=False,steps=1000)==pytest.approx(euro,abs=.005)
    assert binomial_price(100,100,1,.2,curve,kind="put",american=True)>=euro


def test_sec_filings_are_point_in_time_and_annual_only():
    def r(value,start,end,filed):return dict(val=value,start=start,end=end,filed=filed,form="10-K",accn="test")
    raw={"facts":{"us-gaap":{"Revenues":{"units":{"USD":[r(100,"2023-01-01","2023-12-31","2024-02-01"),
        r(110,"2023-01-01","2023-12-31","2025-02-01"),r(30,"2023-10-01","2023-12-31","2024-02-01")]}}}}}
    early=normalize_companyfacts(raw,"2024-12-31")
    late=normalize_companyfacts(raw,"2025-12-31")
    assert early[0]["values"]["revenue"]["value"]==100
    assert late[0]["values"]["revenue"]["value"]==110


def test_missing_accounting_is_not_false_safety_and_loss_tax_refund():
    diag=financial_diagnostics([{ "period":"2025-12-31","values":{"revenue":{"value":100.}}}],100)
    assert "beneish_m" not in diag["metrics"]
    assert diag["missing"]
    assert float(fcff(-100,.25,0,0,0))==-100


def test_eva_reconciles_year_end_dcf():
    r=value_model(DCFAssumptions(discount=DiscountConvention.YEAR_END))
    assert r.ev_eva==pytest.approx(r.ev,rel=1e-11)


def test_bear_cannot_improve_negative_margin_or_falling_revenue():
    m=DCFAssumptions(growth=[-.3]*5,ebit_margin=[-.2]*5,n_years=5,scenario=Scenario.BEAR)
    bear=apply_scenario(m)
    assert all(g < -.3 for g in bear.growth)
    assert all(v < -.2 for v in bear.ebit_margin)


@pytest.fixture(scope="module")
def analysis():
    return analyze(demo_context(ValuationConfig(simulations=100,exit_multiple=10)))


def test_workbook_has_formulas_caches_change_control_and_separate_terminals(analysis):
    analysis=dict(analysis,diagnostics={"metrics":{"beneish_m":-2.5},"missing":["missing one","missing two"],"notes":["interpretation caveat"]})
    content=build_company_workbook(analysis)
    values=openpyxl.load_workbook(BytesIO(content),data_only=True)
    formulas=openpyxl.load_workbook(BytesIO(content),data_only=False)
    assert len(values.sheetnames)>=20
    assert "18_Dividendos" in values.sheetnames
    assert values["03_DCF_Base"]["B33"].value==pytest.approx(analysis["layers"]["2"]["metrics"]["base_price"])
    assert formulas["03_DCF_Base"]["B33"].data_type=="f"
    assert formulas["08_Escenarios12"]["F7"].data_type=="f"
    assert values["00_Resumen"]["B12"].value=="SNAPSHOT ORIGINAL"
    assert values["06_Terminal_Puente"]["E14"].value==pytest.approx(analysis["layers"]["2"]["metrics"]["scenarios"]["base"]["exit_target_price"])
    assert not any('IFERROR' in str(c.value) for s in formulas for row in s for c in row if c.data_type=="f")


def test_derived_dcf_votes_and_uncalibrated_subjectivity_are_separate(analysis):
    assert "4" not in analysis["final"]["weights"] and "6" not in analysis["final"]["weights"]
    assert "subjective" not in analysis["final"]["weights"]
    prices=[x["target_price"] for x in analysis["stress_scenarios"] if x["target_price"] is not None]
    assert len(set(round(p,6) for p in prices))>8


def test_generated_reasoning_is_transport_output_and_requires_citations(analysis):
    text="Revisión generada por un modelo de prueba, vinculada a las hipótesis del terminal."
    valid=lambda prompt,schema:{"sections":[{"title":title,"reasoning_summary":text,"evidence_ids":["F08"]} for title in ("Tesis","Riesgo","Revisión")]}
    r=generate_review(analysis,transport=valid)
    assert r["status"]=="GENERATED_UNVERIFIED"
    assert r["sections"][0]["reasoning_summary"]==text
    bad=lambda prompt,schema:{"sections":[{"title":"x","reasoning_summary":"text","evidence_ids":["F99"]}]*3}
    assert generate_review(analysis,transport=bad)["status"]=="ERROR"
    invalid=[dict(title="bad",reasoning_summary="Una terminal growth negativa invalida el modelo.",evidence_ids=["F07"])]*3
    with pytest.raises(ValueError):validate_review(analysis,invalid,evidence_for(analysis))


def test_online_start_screen_and_warrant_ui_without_fake_feed():
    from streamlit.testing.v1 import AppTest
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"),default_timeout=45).run()
    assert not app.exception
    assert "company_analysis" not in app.session_state
    app.sidebar.radio[0].set_value("Warrants").run()
    assert not app.exception
    next(b for b in app.button if b.label=="Calcular warrant y escenarios").click().run()
    assert not app.exception
    assert app.session_state["warrant_analysis"]["result"]["parity"]==10.
