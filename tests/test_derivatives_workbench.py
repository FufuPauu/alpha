"""Warrant screenshot regression and pricing/research measure identities."""
from dataclasses import replace
from datetime import datetime,timezone
import numpy as np
import pandas as pd
import pytest

from data.derivatives_research import build_derivatives_research,underlying_research
from data.warrant_service import analyze_warrant
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm
from financial_core.warrants import WarrantContract,american_price,binomial_price


def test_tsla_deep_itm_american_call_screenshot_does_not_fail_w05():
    s,k,t,v=390.395,90.,1.95352669,.5957585937443277
    c=WarrantContract(k,t,1.,exercise_style="american",underlying_currency="USD",settlement_currency="EUR")
    result=analyze_warrant(c,spot=s,volatility=v,zero_rate=.03)
    exact=bsm(s,k,t,v,DiscountCurve.flat(.03,"USD"))["price"]
    assert result["result"]["theoretical_price"]==pytest.approx(exact,rel=1e-13)
    assert result["result"]["early_exercise_premium"]==0
    assert result["result"]["pricing_method"]=="no_early_exercise_theorem"
    assert not any(c["status"]=="FAIL" for c in result["checks"])
    # Adjacent coarse CRR grids oscillate; a small adjacent difference does not
    # itself certify proximity to the exact European value.
    a=binomial_price(s,k,t,v,DiscountCurve.flat(.03),steps=500)
    b=binomial_price(s,k,t,v,DiscountCurve.flat(.03),steps=1000)
    assert exact-b>2*abs(a-b)


@pytest.mark.parametrize("kind,q",[("put",.01),("call",.12)])
def test_american_premium_control_preserves_exercise_and_high_grid_reference(kind,q):
    curve=DiscountCurve.flat(.05,"USD")
    euro=bsm(100,105,1.5,.3,curve,q,kind)["price"]
    controlled=american_price(100,105,1.5,.3,curve,kind,q,steps=1000)
    fine=binomial_price(100,105,1.5,.3,curve,kind,q,steps=4000)
    assert controlled>=max(euro,max((1 if kind=="call" else -1)*(100-105),0))
    assert controlled==pytest.approx(fine,abs=.01)
    envelope=analyze_warrant(WarrantContract(105,1.5,10,kind=kind,exercise_style="american",underlying_currency="USD",settlement_currency="USD"),spot=100,volatility=.3,zero_rate=.05,dividend_yield=q)
    assert all(n["status"]!="FAIL" for n in envelope["checks"])


def test_research_surfaces_and_q_probabilities_use_same_contract_units():
    c=WarrantContract(100,1.,10,underlying_currency="USD",settlement_currency="EUR",settlement_per_underlying_fx=.9)
    e=analyze_warrant(c,spot=100,volatility=.2,zero_rate=.03,ask=1.1,bid=1.,quantity=100)
    r=build_derivatives_research(e,paths=2000,seed=19)
    surface=r["surface"]
    assert np.shape(surface["prices"])==(11,21)
    assert surface["prices"][5][10]==pytest.approx(e["result"]["theoretical_price"],rel=1e-12)
    q=r["probabilities"]["q"]
    assert 0<q["profit_at_expiry"]<q["itm"]<1
    assert r["diagnostics"]["fx_status"]=="CONSTANT_FX_ASSUMPTION_NOT_QUANTO"
    mc=next(x for x in r["model_comparison"] if x["model"].startswith("GBM"))
    assert abs(mc["difference_to_bsm"])<5*mc["standard_error"]
    assert r["probabilities"]["p_historical"]["status"]=="UNAVAILABLE"
    assert e["result"]["hedge_underlying_units"]<0
    assert e["result"]["hedge_underlying_units"]+e["result"]["delta_equivalent_underlying_units"]==pytest.approx(0)
    from reports.warrant_workbook import build_warrant_workbook
    from io import BytesIO
    import openpyxl
    e["research"]=r
    book=openpyxl.load_workbook(BytesIO(build_warrant_workbook(e)),data_only=True)
    assert len(book.sheetnames)==8
    assert book["Resumen"]["B17"].value==pytest.approx(e["result"]["hedge_underlying_units"])
    assert book["Resumen"]["B21"].value==pytest.approx(e["result"]["delta_equivalent_underlying_units"])
    assert book["Superficies"]["L12"].value==pytest.approx(e["result"]["theoretical_price"])


def test_hedge_trade_offsets_the_delta_exposure_instead_of_doubling_it():
    for kind in ("call","put"):
        e=analyze_warrant(WarrantContract(100,1,10,kind=kind,underlying_currency="USD",settlement_currency="EUR",settlement_per_underlying_fx=.9),spot=100,volatility=.2,quantity=100)
        r=e["result"]
        assert r["hedge_underlying_units"]*.9+100*r["delta_per_warrant"]==pytest.approx(0)
        assert r["hedge_underlying_units"]<0 if kind=="call" else r["hedge_underlying_units"]>0


def test_historical_probability_has_explicit_drift_and_horizon_not_q_forecast():
    rng=np.random.default_rng(9)
    dates=pd.bdate_range(end="2026-10-31",periods=600)
    p=100*np.exp(np.cumsum(rng.normal(.0005,.01,len(dates))))
    history=[dict(date=d.date().isoformat(),close=float(x)) for d,x in zip(dates,p)]
    e=analyze_warrant(WarrantContract(100,.25,10),spot=100,volatility=.2,ask=.5,bid=.49,quantity=20)
    r=build_derivatives_research(e,history,paths=1000)
    h=r["probabilities"]["p_historical"]
    assert h["status"]=="CONDITIONAL_SCENARIOS" and h["horizon_sessions"]==63
    assert len(h["models"])==2
    assert all(0<=m["profit_at_expiry"]<=1 and m["es95"]>=m["var95"] for m in h["models"])
    assert "not a forecast" in h["definition"]
    long=analyze_warrant(WarrantContract(100,4,10),spot=100,volatility=.2)
    assert build_derivatives_research(long,history,paths=1000)["probabilities"]["p_historical"]["status"]=="UNSUPPORTED_HORIZON"
