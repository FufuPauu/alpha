"""Cross-layer behavior, missing data, penalties, replay and convergence."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import re
import numpy as np
import pytest
from config.valuation import ValuationConfig
from data.fetcher import DataFetcher
from layers.contracts import AnalysisContext, LayerResult
from layers.layer_2_fundamental import ddm, residual_income
from layers.layer_7_ml import walk_forward_ml
from subjectivity.agents import run_bots
from validation.confidence_engine import aggregate, rating
from validation.cross_layer_nodes import validate, NodeResult
from valuation.demo import demo_context
from valuation.input_loader import context_from_payload
from valuation.models import DiscountConvention
from valuation.pipeline import analyze, export_analysis


@pytest.fixture(scope="module")
def result():
    return analyze(demo_context(ValuationConfig(simulations=1000, exit_multiple=10.)))


def test_all_nine_layers_and_six_bots_execute_with_supported_evidence(result):
    assert len(result["layers"]) == 9
    assert all(r["status"] == "OK" for r in result["layers"].values())
    assert result["bots"]["active_bots"] == 6
    assert len(result["nodes"]) == 10
    assert not any(c["status"] == "FAIL" for c in result["checkpoints"])
    assert result["mode"] == "illustrative"


@pytest.mark.parametrize("convention", list(DiscountConvention))
def test_zero_uncertainty_mc_reconciles_dcf(convention):
    ctx = demo_context(ValuationConfig(simulations=100, growth_sigma=0., margin_sigma=0., wacc_sigma=0., terminal_growth_sigma=0.))
    ctx.assumptions.discount = convention
    ctx.assumptions.nol_balance = 10.
    r = analyze(ctx)
    assert r["layers"]["4"]["target_price"] == pytest.approx(r["layers"]["2"]["metrics"]["base_price"], rel=1e-11)


def test_missing_dependencies_skip_and_reduce_coverage():
    demo = demo_context(ValuationConfig(simulations=100))
    ctx = AnalysisContext(demo.assumptions, demo.config)
    result = analyze(ctx)
    for k in ("0", "1", "5", "6", "7", "8"):
        assert result["layers"][k]["status"] == "SKIPPED"
    nodes = {n["node"]: n for n in result["nodes"]}
    assert nodes["V-01"]["status"] == "SKIPPED"
    assert nodes["V-02"]["status"] in {"PASS", "WARNING"}
    assert nodes["V-09"]["status"] in {"PASS", "WARNING"}
    assert result["final"]["node_coverage"] < 1


def test_distress_override_and_explicit_penalty_mapping():
    ctx = demo_context(ValuationConfig(simulations=100))
    ctx.results = {2: LayerResult(2, "DCF", confidence=1., target_price=100.),
                   1: LayerResult(1, "Peers", confidence=1., target_price=100.),
                   7: LayerResult(7, "Accounting", confidence=.8, metrics={"altman_z": 1.})}
    nodes = validate(ctx)
    assert next(n for n in nodes if n.node == "V-10").status == "FAIL"
    bots = dict(score=None)
    final = aggregate(ctx, nodes, bots)
    assert final["raw_rating"] == "STRONG BUY" and final["rating"] == "HOLD"
    n = NodeResult("V-01", "FAIL", "Text mentioning another layer must not affect mappings")
    assert n.affected_layers == (1, 2)
    penalized = aggregate(ctx, [n], bots)
    assert penalized["effective_weights"]["1"] == pytest.approx(.1)
    assert penalized["effective_weights"]["2"] == pytest.approx(.15)


def test_wacc_lower_than_kd_not_automatically_fail():
    ctx = demo_context(ValuationConfig(simulations=100))
    ctx.results[3] = LayerResult(3, "Capital", confidence=1., metrics=dict(wacc=.05, kd=.06, ke=.06, rf=.04))
    n = next(n for n in validate(ctx) if n.node == "V-02")
    assert n.status == "WARNING"


def test_ddm_constant_growth_and_ri_no_excess_returns():
    r = ddm(1., .03, .03, .08)
    assert r["target_price"] == pytest.approx(1.03/(.08-.03))
    ri = residual_income(20., .08, .4, .08)
    assert ri["target_price"] == pytest.approx(20.)


def test_financials_activate_ri_instead_of_fcff():
    ctx = demo_context(ValuationConfig(simulations=100))
    ctx.data["fundamentals"].update(sector="Financial Services", book_value_per_share=20., roe=.12, payout_ratio=.4)
    r = analyze(ctx)
    assert "residual_income" in r["layers"]["2"]["metrics"]
    assert "scenarios" not in r["layers"]["2"]["metrics"]
    assert r["layers"]["4"]["status"] == "SKIPPED"


def test_replay_snapshot_is_reproducible(result):
    replay = analyze(context_from_payload(result))
    assert replay["final"] == result["final"]
    assert replay["layers"] == result["layers"]
    assert replay["reproducibility"]["snapshot_sha256"] == result["reproducibility"]["snapshot_sha256"]


def test_export_pdf_page_count_and_workbook(result, tmp_path):
    path = export_analysis(result, tmp_path)
    pdf = next(path.glob("*_full_report.pdf")).read_bytes()
    assert pdf.startswith(b"%PDF")
    assert 10 <= len(re.findall(rb"/Type\s*/Page\b", pdf)) <= 15
    assert next(path.glob("*.xlsx")).read_bytes().startswith(b"PK")
    assert json.loads((path/"summary.json").read_text(encoding="utf-8"))["final"] == result["final"]
    assert (path/"charts"/"plotly.min.js").exists()
    assert "DEMO ILUSTRATIVA" in (path/"index.html").read_text(encoding="utf-8")


def test_fetch_cache_ttl_and_failure_do_not_fabricate(tmp_path):
    calls = []
    def provider(ticker):
        calls.append(ticker)
        return dict(price=100.)
    client = DataFetcher(tmp_path, provider=provider, retries=1)
    assert client.fetch("AAPL").status == "OK"
    assert client.fetch("AAPL").status == "OK" and len(calls) == 1
    def fail(ticker):
        raise RuntimeError("offline")
    client.provider = fail
    stale = client.fetch("AAPL", refresh=True)
    assert stale.status == "STALE" and stale.confidence == .2
    assert client.fetch("MSFT").status == "ERROR"
    with pytest.raises(ValueError):
        client.fetch("../../escape")


def test_walk_forward_purges_forward_labels():
    rng = np.random.default_rng(4)
    x = rng.normal(size=(180, 3))
    dates = np.arange("2008-01", "2023-01", dtype="datetime64[M]").astype("datetime64[D]")
    ends = (dates.astype("datetime64[M]")+12).astype("datetime64[D]")
    dataset = dict(features=x.tolist(), targets=(.05*x[:, 0]+rng.normal(0, .03, 180)).tolist(),
                   feature_dates=dates.astype(str).tolist(), target_end_dates=ends.astype(str).tolist(),
                   current_features=[.2, .1, -.1], prediction_date="2026-01-01")
    r = walk_forward_ml(dataset)
    assert len(r["folds"]) >= 3
    assert all(f["max_target_end"] < f["prediction_date"] for f in r["folds"])


@pytest.mark.parametrize("up, expected", [(.21, "STRONG BUY"), (.1, "BUY"), (0, "HOLD"), (-.1, "SELL"), (-.21, "STRONG SELL")])
def test_rating_thresholds(up, expected):
    assert rating(up) == expected


def test_subjectivity_never_exceeds_configured_weight(result):
    assert "subjective" not in result["final"]["weights"]
    assert result["final"]["subjective_score"] is not None
