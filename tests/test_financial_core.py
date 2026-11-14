"""Independent numerical benchmarks and financial invariants."""
from datetime import date
from decimal import Decimal
import math
import numpy as np
import pytest
from financial_core.capital import WaccInputs
from financial_core.conventions import DiscountCurve, DayCount, year_fraction
from financial_core.instruments import Instrument, AssetClass, Position
from financial_core.pricing import bsm, implied_vol, FixedBond, merton
from financial_core.risk import portfolio_pnl, loss_risk, fund_nav
from financial_core.stochastic import heston_european, ou_paths
from financial_core.volatility import fit_svi
from valuation.engine import value_model
from valuation.models import DCFAssumptions, DiscountConvention


def test_day_count_and_log_discount_interpolation():
    assert year_fraction(date(2024, 1, 1), date(2025, 1, 1)) == 366/365
    assert year_fraction(date(2024, 1, 31), date(2024, 2, 29), DayCount.THIRTY_E_360) == 29/360
    curve = DiscountCurve((0., 1., 2.), (1., .95, .9))
    assert float(curve.discount(1.5)) == pytest.approx(math.sqrt(.95*.9))
    with pytest.raises(ValueError):
        curve.discount(3.)


def test_capital_target_weights_and_tax_shield():
    inputs = WaccInputs(.04, .02, 1.1, .06, 4000, 1000, .25, target_de=1.)
    result = inputs.calculate()
    beta_u = 1.1/(1+.75*.25)
    ke = .04+beta_u*(1+.75)*.02
    assert result["wacc"] == pytest.approx((ke+.06*.75)/2)
    # WACC below pre-tax Kd is possible and valid.
    assert result["wacc"] < .06


def test_bsm_known_benchmark_parity_and_iv():
    curve = DiscountCurve.flat(math.exp(.05)-1)
    call = bsm(100, 100, 1, .2, curve)
    put = bsm(100, 100, 1, .2, curve, kind="put")
    assert call["price"] == pytest.approx(10.450583572185565, rel=1e-10)
    assert call["price"]-put["price"] == pytest.approx(100-100*math.exp(-.05))
    assert implied_vol(call["price"], 100, 100, 1, curve) == pytest.approx(.2, abs=1e-10)
    with pytest.raises(ValueError):
        implied_vol(110, 100, 100, 1, curve)


@pytest.mark.parametrize("kind", ["call", "put"])
def test_greeks_match_independent_finite_differences(kind):
    curve = DiscountCurve.flat(.04)
    f = lambda s, v: bsm(s, 95, 1.5, v, curve, .01, kind)["price"]
    calc = bsm(100, 95, 1.5, .23, curve, .01, kind)
    h = .01
    assert calc["delta"] == pytest.approx((f(100+h, .23)-f(100-h, .23))/(2*h), rel=1e-6)
    assert calc["gamma"] == pytest.approx((f(100+h, .23)-2*f(100, .23)+f(100-h, .23))/(h*h), rel=1e-5)
    assert calc["vega"] == pytest.approx((f(100, .23001)-f(100, .22999))/.00002, rel=1e-6)


def test_bond_par_ytm_and_finite_difference_duration():
    annual_rate = (1+.05/2)**2-1
    bond = FixedBond(100, .05, 5, 2)
    price = bond.price(DiscountCurve.flat(annual_rate))["dirty"]
    a = bond.analytics(price)
    assert price == pytest.approx(100)
    assert a["ytm"] == pytest.approx(.05)
    t, cf = bond.cashflows()
    price_y = lambda y: float(np.sum(cf/(1+y/2)**(2*t)))
    h = 1e-5
    duration = -(price_y(.05+h)-price_y(.05-h))/(2*h*price)
    assert a["modified_duration"] == pytest.approx(duration, rel=1e-8)
    assert bond.price(DiscountCurve.flat(.08))["dirty"] < price
    assert a["dv01"] == pytest.approx(price*duration*.0001)


def test_bond_clean_dirty_and_currency():
    bond = FixedBond(100, .06, 3, 2, .1)
    result = bond.price(DiscountCurve.flat(.04))
    assert result["dirty"]-result["clean"] == pytest.approx(.6)
    with pytest.raises(ValueError):
        bond.price(DiscountCurve.flat(.04, "EUR"))


def test_merton_recovers_synthetic_asset_parameters():
    curve = DiscountCurve.flat(math.exp(.04)-1)
    assets, debt, vol = 150., 100., .2
    c = bsm(assets, debt, 1., vol, curve)
    equity_vol = c["delta"]*assets*vol/c["price"]
    result = merton(c["price"], debt, equity_vol, 1., curve)
    assert result["asset_value"] == pytest.approx(assets, rel=1e-6)
    assert result["asset_vol"] == pytest.approx(vol, rel=1e-6)
    assert result["measure"] == "Q"
    assert 0 < result["probability_default_q"] < 1


def test_ev_equity_bridge_cash_is_added_once_and_terminal_at_year_end():
    m = DCFAssumptions(n_years=5)
    r = value_model(m)
    expected = r.ev+m.cash-m.gross_debt-m.lease_pv-m.unfunded_pension-m.minorities+m.associates+r.nol_pv
    assert r.equity_value == pytest.approx(expected)
    assert r.pv_tv == pytest.approx(r.tv/(1+r.wacc)**5)
    zero_cash = value_model(DCFAssumptions(n_years=5, cash=0.))
    assert r.equity_value-zero_cash.equity_value == pytest.approx(m.cash)


def test_portfolio_signed_multiplier_fx_and_decimal_nav():
    pos = [Position(Instrument("A", AssetClass.OPTION, "EUR"), Decimal("-2"), Decimal("100"))]
    pnl = portfolio_pnl(pos, {"A": 5.}, {"A": [4., 6.]}, "USD", {"EUR": 1.1})
    np.testing.assert_allclose(pnl, [220, -220])
    risk = loss_risk(pnl)
    assert risk["expected_shortfall_loss"] == pytest.approx(220)
    assert fund_nav([Decimal("0.3")], [Decimal("0.1")], Decimal("2")) == Decimal("0.1")


def test_heston_constant_variance_matches_bsm_with_sampling_tolerance():
    curve = DiscountCurve.flat(.04)
    h = heston_european(100, 100, 1., curve, v0=.04, kappa=1., theta=.04, vol_of_vol=0., rho=0., paths=20000, steps=60)
    expected = bsm(100, 100, 1, .2, curve)["price"]
    assert abs(h["price"]-expected) < 4*h["sampling_standard_error"]


def test_exact_ou_zero_noise_and_svi_flat_smile():
    paths = ou_paths(0., 1., 2., 0., 1., 10, 3)
    assert paths[0, -1] == pytest.approx(1-math.exp(-2))
    svi = fit_svi(np.linspace(-.3, .3, 9), np.full(9, .2), 1.)
    assert svi["rmse_total_variance"] < 1e-5
