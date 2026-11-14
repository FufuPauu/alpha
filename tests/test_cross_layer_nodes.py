"""All ten node triggers use explicit fields and affect the intended layers."""
from dataclasses import replace
import pytest
from config.valuation import ValuationConfig
from layers.contracts import LayerResult
from validation.cross_layer_nodes import validate
from validation.confidence_engine import aggregate
from valuation.demo import demo_context
from valuation.input_loader import context_from_payload
from valuation.pipeline import analyze


@pytest.fixture
def ctx():
    r = analyze(demo_context(ValuationConfig(simulations=100)))
    ctx = context_from_payload(r)
    ctx.results = {int(k): LayerResult(**v) for k, v in r["layers"].items()}
    return ctx


def node(ctx, name):
    return next(n for n in validate(ctx) if n.node == name)


def test_v01_multiples_divergence(ctx):
    ctx.results[1].target_price = 10000.
    assert node(ctx, "V-01").status == "WARNING"


def test_v02_invalid_wacc_and_destroyed_value(ctx):
    ctx.results[3].metrics.update(wacc=.9)
    assert node(ctx, "V-02").status == "FAIL"


def test_v03_median_divergence(ctx):
    ctx.results[4].metrics["percentiles"]["p50"] = 10000.
    assert node(ctx, "V-03").status == "WARNING"


def test_v04_recession_requires_adverse_recalculation(ctx):
    ctx.results[6].metrics.update(regime="Recession", recession_probability=.85, recession_sector_growth=-.02, adjusted_target=20.)
    n = node(ctx, "V-04")
    assert n.status == "FAIL"
    assert n.metrics["adverse_recalculated_target"] == 20.


def test_v05_volatility_overlay_units_are_bps(ctx):
    ctx.results[5].metrics.update(atm_iv=.6, hist_vol_median=.2, hist_vol_p75=.3)
    n = node(ctx, "V-05")
    assert n.status == "WARNING"
    assert n.metrics["proposed_wacc_overlay_bps"] == pytest.approx(100.)
    assert n.metrics["overlay_scenario_price"] < ctx.results[2].metrics["base_price"]


def test_v06_value_trap(ctx):
    ctx.results[0].metrics["qualitative_score"] = .2
    ctx.results[2].metrics["base_price"] = ctx.assumptions.market_price*1.5
    assert node(ctx, "V-06").status == "WARNING"


def test_v07_credit_spread_divergence(ctx):
    ctx.results[8].metrics["spread_trend"] = .01
    ctx.results[2].metrics["base_price"] = ctx.assumptions.market_price*1.5
    assert node(ctx, "V-07").status == "WARNING"


def test_v08_ml_divergence(ctx):
    ctx.results[7].metrics.update(predicted_return_12m=-.3, confidence=.9, signal="SELL")
    ctx.results[2].metrics["base_price"] = ctx.assumptions.market_price*1.5
    assert node(ctx, "V-08").status == "WARNING"


def test_v09_fragile_upside(ctx):
    ctx.results[2].metrics["shock_price"] = ctx.assumptions.market_price*.8
    n = node(ctx, "V-09")
    assert n.status == "WARNING"
    assert n.magnitude == pytest.approx(-.2)


def test_v10_beneish_and_recession_rating_override(ctx):
    ctx.results[7].metrics["beneish_m"] = 0.
    assert node(ctx, "V-10").status == "FAIL"
    ctx.results[2].target_price = 100.
    ctx.results[6].metrics["recession_probability"] = .9
    r = aggregate(ctx, validate(ctx), dict(score=None))
    assert r["rating"] in {"SELL", "STRONG SELL"}
