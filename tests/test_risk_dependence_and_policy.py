"""Dependence, multiplicity and portfolio policy must change reported conclusions."""
from decimal import Decimal
import numpy as np
import pandas as pd
import pytest

from financial_core.instruments import AssetClass,Instrument,Position
from financial_core.market_statistics import dependence_adjusted_sharpe,market_statistics
from financial_core.matrix_analytics import evaluate_matrix
from financial_core.risk import loss_risk,portfolio_pnl,fund_nav
from validation.predictive_quality import predictive_quality


def ar_returns(rho,n=20000):
    innovations=np.random.default_rng(351).normal(0,.005,n+500)
    values=np.zeros(n+500)
    for i in range(1,len(values)):values[i]=rho*values[i-1]+innovations[i]
    sample=values[500:]
    return sample-sample.mean()+.001


def test_hac_prevents_iid_sharpe_inflation_for_serially_correlated_returns():
    result=dependence_adjusted_sharpe(ar_returns(.65),rf=0,lags=30)
    assert result["status"]=="MEASURED"
    assert result["lag1_autocorrelation"]>.6
    assert 3.8<result["variance_inflation"]<5.3
    assert result["sharpe_hac"]<.55*result["sharpe_iid"]
    negative=dependence_adjusted_sharpe(ar_returns(-.5),rf=0,lags=30)
    assert negative["sharpe_hac"]>1.5*negative["sharpe_iid"]
    iid=dependence_adjusted_sharpe(ar_returns(0),rf=0,lags=30)
    assert .8<iid["variance_inflation"]<1.2


def test_hac_matches_independent_statsmodels_reference_when_available():
    sm=pytest.importorskip("statsmodels.api")
    from statsmodels.stats.sandwich_covariance import cov_hac
    values=ar_returns(.4,n=1000)
    fit=sm.OLS(values,np.ones((len(values),1))).fit()
    reference=cov_hac(fit,nlags=12,use_correction=False)[0,0]*len(values)
    result=dependence_adjusted_sharpe(values,rf=0,lags=12)
    assert result["long_run_variance"]==pytest.approx(reference,rel=1e-12)
    assert dependence_adjusted_sharpe(np.ones(300)*.001,rf=0)["sharpe_hac"] is None


def matrix_histories():
    rng=np.random.default_rng(235)
    dates=pd.bdate_range(end="2026-11-01",periods=600)
    common=rng.normal(.0003,.009,len(dates))
    result={}
    for name,loading in [("A",1.),("B",.6),("C",-.2)]:
        prices=100*np.exp(np.cumsum(loading*common+rng.normal(.0001,.007,len(dates))))
        result[name]=[dict(date=d.date().isoformat(),close=float(p)) for d,p in zip(dates,prices)]
    return result


def test_cap_is_enforced_for_frontier_and_breach_is_not_hidden_for_actual_weights():
    history=matrix_histories()
    r=evaluate_matrix(history,[.7,.2,.1],currencies={t:"USD" for t in history},max_weight=.4)
    assert r["concentration"]["status"]=="POLICY_BREACH"
    assert r["portfolio"]["policy_status"]=="REVIEW_REQUIRED"
    assert r["frontier"]
    for point in r["frontier"]:
        assert max(point["weights"])<=.4+1e-7
        assert sum(point["weights"])==pytest.approx(1,abs=1e-7)
    assert r["portfolio"]["correlation_stress"]["annualized_volatility"]>=r["portfolio"]["annualized_volatility"]
    assert np.linalg.eigvalsh(r["portfolio"]["correlation_stress"]["covariance"]).min()>0
    assert not r["alignment"]["same_instant_closes_verified"]
    assert r["portfolio"]["historical_sharpe"]==r["portfolio"]["dependence_diagnostics"]["sharpe_hac"]
    with pytest.raises(ValueError):evaluate_matrix(history,max_weight=.3)
    with pytest.raises(ValueError):evaluate_matrix(history,[.500005,.25,.25])
    unique=evaluate_matrix(history,currencies={t:"USD" for t in history},max_weight=1/3)
    assert len(unique["frontier"])==1
    assert unique["frontier"][0]["weights"]==pytest.approx([1/3]*3)


def test_scenario_pnl_rejects_nonfinite_state_but_accepts_negative_futures_prices():
    positions=[Position(Instrument("F",AssetClass.FUTURE,"USD"),Decimal("2"))]
    assert portfolio_pnl(positions,{"F":10},{"F":[-37,20]},"USD").tolist()==[-94,20]
    with pytest.raises(ValueError):portfolio_pnl(positions,{"F":np.nan},{"F":[1,2]},"USD")
    foreign=[Position(Instrument("F",AssetClass.FUTURE,"EUR"),Decimal("2"))]
    with pytest.raises(ValueError):portfolio_pnl(foreign,{"F":10},{"F":[1,2]},"USD",{"EUR":np.inf})
    invalid=[Position(Instrument("F",AssetClass.FUTURE,"USD"),Decimal("NaN"))]
    with pytest.raises(ValueError):portfolio_pnl(invalid,{"F":10},{"F":[1,2]},"USD")
    with pytest.raises(ValueError):fund_nav([Decimal("Infinity")],[],Decimal("1"))


def test_es_exact_tail_count_and_large_finite_losses():
    r=loss_risk([-10]+[0]*19,.95)
    assert r["tail_observations"]==1 and r["effective_tail_mass"]==1
    assert r["var_loss"]==0 and r["expected_shortfall_loss"]==10
    assert r["estimation_status"]=="LIMITED_TAIL_SAMPLE"
    large=loss_risk([-1e308,-1e308,-1e308,0],.5)
    assert np.isfinite(large["expected_shortfall_loss"])
    assert large["expected_shortfall_loss"]==pytest.approx(1e308)


def test_declared_multiple_trials_and_oos_scope_are_explicit():
    actual=np.random.default_rng(65).normal(.01,.1,240)
    good=predictive_quality(actual,actual,np.zeros(240),block_length=5,trials=2)
    assert good["status"]=="OOS_CANDIDATE"
    searched=predictive_quality(actual,actual,np.zeros(240),block_length=5,trials=10000)
    assert searched["status"]=="MULTIPLE_TESTING_RESOLUTION_INSUFFICIENT"
    assert searched["adjusted_p_value"]>good["adjusted_p_value"]
    assert "does not verify PIT" in good["validation_scope"]
    with pytest.raises(ValueError):predictive_quality(actual,actual,np.zeros(240),trials=0)
    with pytest.raises(ValueError):predictive_quality(actual,actual,np.zeros(240),block_length=0)


def test_market_statistics_reports_scope_and_both_sharpes():
    history=matrix_histories()["A"]
    r=market_statistics(history,paths=100)
    assert r["metrics"]["sharpe"]==r["metrics"]["sharpe_hac"]
    assert r["metrics"]["sharpe_iid"] is not None
    assert "intraday" in r["metrics"]["drawdown_definition"]
    assert "Current provider-adjusted" in r["validation_scope"]["data_vintage"]
    for model in r["prediction_diagnostics"]["models"]:assert model["declared_trials"]==2
