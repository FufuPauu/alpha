"""Legacy DCF inputs now share the same data and unit definitions."""
from dataclasses import replace
import pytest
from data.fetcher import FetchResult, assumptions_from_snapshot
from valuation.engine import value_model
from valuation.extractor import assumptions_from_mapping, assumptions_from_yahoo, try_extract


def test_mapping_preserves_zero_and_uses_explicit_units():
    p = dict(revenue=1000., cash=0., debt=0., marketCap=4000., beta=1., price=40., sharesOutstanding=100.,
             growth=[.05]*5, ebit_margin=[.2]*5, rf=.04, erp=.02, kd=.055, tax_rate=.25,
             g_terminal=.02, da_pct_sales=.04, capex_pct_sales=.05, nwc_pct_sales=.08, nwc0=80., units="millions")
    m = assumptions_from_mapping(p)
    assert m.cash == 0 and m.gross_debt == 0
    absolute = dict(p, units="absolute")
    for key in ("revenue", "cash", "debt", "marketCap", "sharesOutstanding", "nwc0"):
        absolute[key] *= 1e6
    other = assumptions_from_mapping(absolute)
    assert value_model(m).target_price == pytest.approx(value_model(other).target_price)
    with pytest.raises(ValueError, match="Falta input"):
        assumptions_from_mapping({"ticker": "AAPL"})


def test_yahoo_legacy_adapter_matches_shared_snapshot(monkeypatch):
    from data.fetcher import DataFetcher
    snapshot = FetchResult("TEST", status="OK", confidence=.8, data=dict(price=40., currency="USD", company="Observed fixture",
        fundamentals=dict(revenue=1000e6, ebit=200e6, shares=100e6, market_cap=4000e6, cash=400e6, debt=1000e6,
            beta=1.1, depreciation=40e6, capex=-50e6, revenue_growth=.05, current_assets=600e6,
            current_liabilities=200e6, current_debt=80e6, total_assets=6000e6)))
    monkeypatch.setattr(DataFetcher, "fetch", lambda self, ticker: snapshot)
    absolute, _ = assumptions_from_snapshot(snapshot, erp=.02, risk_free_rate=.04, cost_of_debt=.055)
    millions = assumptions_from_yahoo("TEST")
    assert millions.source.value == "extract"
    assert millions.revenue0 == absolute.revenue0/1e6
    assert value_model(millions).target_price == pytest.approx(value_model(absolute).target_price)


def test_failed_extract_never_returns_demo(monkeypatch):
    import valuation.extractor as extractor
    def fail(*args, **kwargs):
        raise ValueError("No observations")
    monkeypatch.setattr(extractor, "assumptions_from_yahoo", fail)
    model, status = try_extract("MISSING")
    assert model is None
    assert status == "No observations"
