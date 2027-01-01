from copy import deepcopy
from datetime import date, timedelta
from math import nan

import pytest

from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCP
from finding_alphas.adapters.http import SourceError, Http
from finding_alphas.adapters.providers import Providers
from finding_alphas.research.hub_committee import committee, positive_ev
from finding_alphas.research.financial_hub_pipeline import causal_noise_filter
from finding_alphas.research.math_approval import review_snapshot


def test_source_exclusivity():
    with pytest.raises(ValueError):
        FinancialHubMCP("https://mcp.financial-hub.es.example.com/mcp")
    providers = Providers(Http(None))
    for fn,args in [(providers.yahoo_profile,("TEST",)), (providers.screen,("us",0,True)),
                    (providers.http.get,("sec","https://data.sec.gov"))]:
        with pytest.raises(SourceError):
            fn(*args)


def test_committee_isolated_and_reproducible():
    points = [dict(date=str(date(2020,1,1)+timedelta(days=i)),value=(-1)**i*.004+.0001)
              for i in range(1000)]
    points[200]["value"] = -.70
    view = causal_noise_filter(points,window=31)
    before = deepcopy(view)
    years = [{"balance":"PASS"}]*2
    valuation = dict(price=12,upside=.2,assumptions=dict(discount_rate=.09,terminal_growth=.02))
    report = committee(view, valuation, years)
    assert report==committee(view,valuation,years) and view==before
    assert min(report["agent_synthesis"]["raw_returns"])<-.6
    assert "neural" not in report["agent_synthesis"]["included_models"]
    assert report["independent_models"]["neural"]["result"]["examples"]>0
    assert report["agent_synthesis"]["conservative_ev"]<0


@pytest.mark.parametrize("stress",[0,-.01,nan,float("inf"),None,True])
def test_ev_requires_positive_finite_stress_and_lineage(stress):
    snapshot = dict(hub_parameters={"seed":42},valuation={"upside":.1},
                    pre_delivery_audit=dict(agent_synthesis=dict(status="COMPLETED",cost=.005,
                    net_ev=.1,horizon_sessions=63,conservative_ev=stress)))
    assert not positive_ev(snapshot)
    assert not review_snapshot(snapshot)["delivery_allowed"]


def test_sizing_without_forecast_cannot_buy():
    from test_quant_batch import intent,empty_exposure,solve_purchases
    result = solve_purchases([intent("ABC",100,.032)],empty_exposure(),2500000,140000)
    assert not result["orders"]
    assert result["capital_decisions"]["ABC"]["status"]=="NO_APPROVED_EXPECTATION"


def test_neural_checkpoint_advances_only_for_new_mature_labels():
    from finding_alphas.research.hub_committee import neural
    rows = [dict(date=str(date(2020,1,1)+timedelta(days=i)),value=(-1)**i*.004+.0001)
            for i in range(1000)]
    initial = neural(causal_noise_filter(rows[:900]))
    same = neural(causal_noise_filter(rows[:900]) | dict(checkpoint=initial))
    assert same["weights"]==initial["weights"] and not same["updates"]
    extended = neural(causal_noise_filter(rows) | dict(checkpoint=initial))
    assert extended["weights"]==neural(causal_noise_filter(rows))["weights"]
    assert extended["examples"]==initial["examples"]+1
    for bad in (dict(examples=0), dict(loss_sum=-1), dict(baseline_sum=nan), dict(weights=[nan]*6)):
        with pytest.raises(ValueError):
            neural(causal_noise_filter(rows) | dict(checkpoint=initial | bad))


@pytest.mark.parametrize("threshold", [0, -1, True, nan, float("inf"), None])
def test_hampel_requires_positive_finite_threshold(threshold):
    with pytest.raises(ValueError):
        causal_noise_filter([dict(date="2026-01-01", value=.01)], threshold=threshold)


def test_rejects_modified_capture_before_archival(tmp_path):
    from finding_alphas.research.financial_hub_pipeline import capture_tool_call, persist_capture
    from types import SimpleNamespace
    client = SimpleNamespace(call_tool=lambda *args: {"price":10})
    raw = capture_tool_call(client,"get_prices",{})
    raw["raw_result"]["price"] = 20
    with pytest.raises(ValueError):
        persist_capture(tmp_path,raw)


def test_primary_ticker_resolution_rejects_ambiguous_stocks():
    from finding_alphas.research.hub_inputs import resolve_equity
    listing = dict(assetType="stock",isPrimary=True,mic="XMAD")
    rows = [dict(value="ITX",status="ambiguous",candidates=[listing,listing|dict(mic="XLON")])]
    with pytest.raises(ValueError):
        resolve_equity(rows,"ITX")
    assert resolve_equity(rows,"ITX.XMAD")["mic"]=="XMAD"
    rows[0]["candidates"][1]["assetType"]="etf"
    assert resolve_equity(rows,"ITX")["mic"]=="XMAD"

def test_primary_listing_variants_require_unique_consistent_identity():
    from finding_alphas.research.hub_inputs import primary_listing
    row = dict(listingId=123, mic="XSHG", currency="CNY", isPrimary=True)
    other = dict(row, listingId=456)
    assert primary_listing(dict(primaryListing=row), row) == row
    assert primary_listing(dict(listings=[row, dict(other, isPrimary=False)]), row) == row
    for profile in ({}, dict(listings=[row, other]), dict(primaryListing=row, listings=[other]),
                    dict(listings=[dict(row, currency="USD")]), dict(primaryListing=dict(row, isPrimary=False))):
        with pytest.raises(ValueError):
            primary_listing(profile, row)


def test_manager_tail_uses_fractional_block_and_shadow_has_no_vote():
    from finding_alphas.research.hub_committee import review_metrics
    synthesis = dict(raw_returns=[-.30, -.06] + [.04]*10, net_ev=.02)
    network = dict(estimate=-.9)
    snapshot = dict(pre_delivery_audit=dict(agent_synthesis=synthesis,
                    independent_models=dict(neural=dict(result=network))))
    metrics = review_metrics(snapshot)
    assert metrics["worst_decile_mean_net_return"] == pytest.approx((-.305 - .065*.2)/1.2)
    assert metrics["net_loss_frequency"] == pytest.approx(2/12)
    assert metrics["neural_weight"] == 0
    assert metrics["combined_net_ev"] == .02
    network["estimate"] = .9
    assert review_metrics(snapshot)["combined_net_ev"] == .02
    synthesis["raw_returns"][0] = nan
    with pytest.raises(ValueError):
        review_metrics(snapshot)


@pytest.mark.parametrize("upside", [True, float("inf"), nan, "10%", None])
def test_ev_requires_numeric_finite_upside(upside):
    synthesis = dict(status="COMPLETED", cost=.005, net_ev=.1, horizon_sessions=63, conservative_ev=.01)
    snapshot = dict(hub_parameters={"seed":42}, valuation={"upside":upside},
                    pre_delivery_audit=dict(agent_synthesis=synthesis))
    assert not positive_ev(snapshot)
    snapshot["valuation"]["upside"] = .2
    assert positive_ev(snapshot)
    synthesis["conservative_ev"] = .11
    assert not positive_ev(snapshot)
