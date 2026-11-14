"""Boundary cases where plausible-looking financial numbers can be wrong."""
import json
import numpy as np
import pandas as pd
import pytest

from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm
from financial_core.warrants import binomial_price,WarrantContract
from financial_core.market_statistics import market_statistics
from financial_core.risk import loss_risk
from data.warrant_service import analyze_warrant


@pytest.mark.parametrize("kind",["call","put"])
@pytest.mark.parametrize("time,vol,spot,rate",[(1e-6,.2,100.,.03),(.001,.8,10.,-.02),(5.,.04,300.,.2)])
def test_european_extremes_keep_greeks_bounds_and_parity(kind,time,vol,spot,rate):
    result=analyze_warrant(WarrantContract(100.,time,10.,kind=kind),spot=spot,volatility=vol,zero_rate=rate)
    r=result["result"]
    assert all(np.isfinite(r[k]) for k in ("theoretical_price","delta_per_warrant","gamma_per_warrant","vega_per_vol_point"))
    assert r["theoretical_price"]>=0 and r["gamma_per_warrant"]>=0 and r["vega_per_vol_point"]>=0
    assert not any(c["status"]=="FAIL" for c in result["checks"])


def test_american_near_expiry_gamma_uses_local_tree_layers():
    # A one-percent spot bump is ~50 standard deviations at this maturity.
    # It incorrectly flattens the ATM gamma. Tree layers resolve that scale.
    t=1e-6
    r=analyze_warrant(WarrantContract(100.,t,10.,exercise_style="american"),spot=100.,volatility=.2,zero_rate=0.)["result"]
    exact=bsm(100.,100.,t,.2,DiscountCurve.flat(0.,"EUR"))
    assert r["gamma_per_warrant"]==pytest.approx(exact["gamma"]/10.,rel=.01)
    assert r["delta_per_warrant"]==pytest.approx(exact["delta"]/10.,abs=1e-5)


def test_american_low_volatility_high_carry_has_positive_probability_fallback():
    c=WarrantContract(100.,1.,10.,kind="put",exercise_style="american")
    r=analyze_warrant(c,spot=100.,volatility=.0001,zero_rate=.2)["result"]
    assert r["tree_method"]=="equal_probability_moment_matched"
    assert np.isfinite(r["theoretical_price"]) and r["theoretical_price"]>=0
    assert -1.000001<=r["delta_per_warrant"]*10<=1e-6


def test_immediate_exercise_has_payoff_derivatives():
    r=analyze_warrant(WarrantContract(120.,1.,10.,kind="put",exercise_style="american"),spot=100.,volatility=.05,zero_rate=.3)["result"]
    assert r["theoretical_price"]==pytest.approx(2.)
    assert r["delta_per_warrant"]==pytest.approx(-.1)
    assert r["gamma_per_warrant"]==pytest.approx(0.)


def test_cascade_detects_finite_but_impossible_vanilla_greeks():
    from validation.math_cascade import warrant_checks
    c=WarrantContract(100.,1.,10.)
    a=analyze_warrant(c,spot=100.,volatility=.2)
    corrupted=dict(a["result"],gamma_per_warrant=-1.)
    checks=warrant_checks(c,a["inputs"],corrupted,DiscountCurve.flat(.03,"EUR"))
    assert next(r for r in checks if r["check"]=="W-02 finite risk")["status"]=="FAIL"


def prices(returns,start="2020-01-01"):
    values=100*np.cumprod(np.r_[1.,1+np.asarray(returns)])
    return [dict(date=str(d.date()),close=float(p)) for d,p in zip(pd.bdate_range(start,periods=len(values)),values)]


def test_empirical_expected_shortfall_uses_exact_tail_probability_mass():
    returns=np.linspace(-.2,.1,252)
    result=market_statistics(prices(returns),paths=100,horizon=5)
    tail=result["tail_risk"]["0.99"]
    ordered=np.sort(-returns)[::-1]
    expected=(ordered[0]+ordered[1]+.52*ordered[2])/2.52
    assert tail["expected_shortfall"]==pytest.approx(expected)
    assert tail["expected_shortfall"]>=tail["var"]
    core=loss_risk(returns,.99)
    assert tail["expected_shortfall"]==pytest.approx(core["expected_shortfall_loss"])
    assert tail["var"]==pytest.approx(core["var_loss"])


def test_shared_es_does_not_average_all_var_boundary_ties():
    # Worst 25% mass is half of the one severe loss plus zero losses. Ties at
    # VaR must not dilute the ES to the unconditional mean.
    r=loss_risk([-10.,0.,0.,0.,0.,0.,0.,0.],.75)
    assert r["var_loss"]==0.
    assert r["expected_shortfall_loss"]==5.


def test_weekly_series_is_not_presented_as_daily_var_and_volatility():
    dates=pd.date_range("2020-01-01",periods=100,freq="W")
    result=market_statistics([dict(date=str(d.date()),close=100.+i) for i,d in enumerate(dates)],paths=100)
    assert result["status"]=="IRREGULAR_SERIES_REVIEW"
    assert "metrics" not in result


def test_constant_series_has_no_fake_skew_or_infinite_sharpe():
    result=market_statistics(prices(np.zeros(300)),paths=100)
    assert result["metrics"]["sharpe"] is None
    assert result["metrics"]["skew"] is None
    json.dumps(result,allow_nan=False)


def test_beta_matches_common_holding_intervals_around_missing_holidays():
    rng=np.random.default_rng(17)
    history=prices(rng.normal(.0003,.01,500))
    # Identical security, but the other source omits every 13th date.
    benchmark=[p for i,p in enumerate(history) if i%13]
    r=market_statistics(history,benchmark=benchmark,paths=100)
    assert r["benchmark_regression"]["beta"]==pytest.approx(1.,abs=1e-10)
    assert r["benchmark_regression"]["r_squared"]==pytest.approx(1.)


@pytest.mark.parametrize("kwargs",[{"rf":-1.},{"spot":-1.},{"paths":100.5},{"horizon":0}])
def test_invalid_statistical_conventions_are_rejected(kwargs):
    with pytest.raises(ValueError):market_statistics(prices(np.zeros(100)),**kwargs)
