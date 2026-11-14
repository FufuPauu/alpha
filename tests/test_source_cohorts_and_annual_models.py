"""Regressions for stale cohorts, dividend units and annual screening scope."""
from copy import deepcopy
from datetime import date,datetime,timezone

import pytest

from config.valuation import ValuationConfig
from data.company_data import load_company_data,statement_quality,StatementFreshnessPolicy
from data.fetcher import DataFetcher,FetchResult,assumptions_from_snapshot
from data.hub_api import HubMarketClient
from financial_core.accounting import financial_diagnostics
from layers.layer_2_fundamental import run as fundamental
from layers.layer_3_cost_capital import run as capital
from tests.test_company_data_coherence import annual,bundle
from valuation.demo import demo_context


def observed(rows,**fundamentals):
    return dict(price=12.,currency="USD",company="Test",fundamentals=dict(shares=10,beta=1,**fundamentals),
                statements=rows,quote_metadata=dict(quote_time=datetime.now(timezone.utc).timestamp()))


def install_sources(monkeypatch,payload,hub):
    monkeypatch.setattr(DataFetcher,"fetch",lambda *a,**k:FetchResult("TEST",payload,"OK",.8,datetime.now(timezone.utc).isoformat()))
    monkeypatch.setattr(HubMarketClient,"bundle",lambda *a,**k:hub)


def test_more_history_does_not_replace_a_newer_completed_fiscal_year(monkeypatch):
    yahoo=[annual(2025,205),annual(2024,150)]
    hub=[annual(y,100) for y in range(2023,2012,-1)]
    install_sources(monkeypatch,observed(yahoo),bundle(hub))
    s=load_company_data("TEST")
    assert s.data["statements"][0]["period"]=="2025-12-31"
    assert s.data["fundamentals"]["revenue"]==205
    assert s.data["fundamentals"]["revenue_growth"]==pytest.approx(205/150-1)
    assert s.data["financial_statement_quality"]["period"]=="2025-12-31"


def test_selected_bank_fy_cannot_inherit_unrelated_vendor_ratios(monkeypatch):
    rows=[annual(y) for y in range(2025,2013,-1)]
    for row in rows:row["report_type"]="banking"
    payload=observed([annual(2025),annual(2024)],sector="Financial Services",roe=.6,payout_ratio=.4,book_value_per_share=999,dividend_per_share=8)
    install_sources(monkeypatch,payload,bundle(rows))
    s=load_company_data("TEST");f=s.data["fundamentals"]
    assert f["roe"] is None and f["payout_ratio"] is None and f["dividend_per_share"] is None
    assert f["book_value_per_share"]==4  # selected FY common-equity fallback / current shares
    assert s.data["vendor_ratio_snapshot"]["roe"]==.6


def test_annual_payout_uses_annual_weighted_shares_not_post_buyback_shares(monkeypatch):
    rows=[annual(2025,common_net_income=10,dividend_per_share=.5),annual(2024,common_net_income=10,dividend_per_share=.25)]
    payload=observed(rows);payload["fundamentals"]["shares"]=5
    install_sources(monkeypatch,payload,dict(status="UNAVAILABLE",sources=[]))
    s=load_company_data("TEST");f=s.data["fundamentals"]
    assert f["payout_ratio"]==pytest.approx(.5)
    assert f["book_value_per_share"]==8
    assert f["dividend_growth"]==1.


def test_london_quote_and_history_convert_pence_independently_once(monkeypatch):
    rows=[annual(2025),annual(2024)]
    for row in rows:
        row["currency"]="GBP"
        for value in row["values"].values():value["currency"]="GBP"
    payload=observed(rows);payload.update(price=1200.,currency="GBp",financial_currency="GBP",
        price_history=[dict(date="2026-11-11",close=1100.),dict(date="2026-11-12",close=1200.)],
        history_metadata=dict(source="Yahoo adjusted history",currency="GBp"))
    # Simulate a current GBP Financial Hub quote replacing stale/unverified Yahoo,
    # while Yahoo's history still consists of pence observations.
    payload["quote_metadata"]={}
    hub=dict(status="PARTIAL",sources=[],statements=[],listing=dict(currency="GBP",mic="XLON",quote=dict(lastPrice=12.,asOf=datetime.now(timezone.utc).isoformat())))
    install_sources(monkeypatch,payload,hub)
    first=load_company_data("TEST.L");second=load_company_data("TEST.L")
    assert first.data["currency"]=="GBP" and first.data["price"]==12.
    assert [p["close"] for p in first.data["price_history"]]==[11.,12.]
    assert second.data["closes"]==[11.,12.]
    assert payload["price_history"][0]["close"]==1100.
    assert first.data["history_metadata"]["raw_currency"]=="GBp"


def test_market_only_instrument_retains_real_quote_history_for_warrants_and_risk(monkeypatch):
    payload=observed([]);payload["price_history"]=[dict(date="2026-11-12",close=12.)]
    install_sources(monkeypatch,payload,dict(status="UNAVAILABLE",sources=[]))
    s=load_company_data("BASKET")
    assert s.status=="PARTIAL" and s.data["price"]==12.
    assert s.data["price_history"]==payload["price_history"]
    assert s.data["financial_statement_quality"]["valuation_allowed"] is False


def test_statement_age_policy_blocks_old_model_without_discarding_observations(monkeypatch):
    policy=StatementFreshnessPolicy(365,730)
    quality=statement_quality("2020-12-31",policy,today=date(2026,11,13))
    assert quality["status"]=="TOO_OLD_FOR_MODEL" and not quality["valuation_allowed"]
    rows=[annual(2020),annual(2019)]
    install_sources(monkeypatch,observed(rows),dict(status="UNAVAILABLE",sources=[]))
    s=load_company_data("TEST",freshness_policy=policy)
    assert s.data["price"]==12.
    with pytest.raises(ValueError,match="antigüedad"):
        assumptions_from_snapshot(s,erp=.02,risk_free_rate=.03)
    assert s.data["valuation_timing"]["report_end"]=="2020-12-31"


def test_ddm_does_not_substitute_revenue_growth_for_missing_dividend_growth():
    ctx=demo_context(ValuationConfig(simulations=100));ctx.data["fundamentals"].pop("dividend_growth")
    ctx.assumptions.growth=[.5]*5;ctx.results[3]=capital(ctx)
    r=fundamental(ctx)
    assert r.status=="OK" and "ddm" not in r.metrics
    ctx.data["fundamentals"]["dividend_growth"]=.03
    r=fundamental(ctx)
    assert r.metrics["ddm"]["stage1_growth"]==.03


@pytest.mark.parametrize("mutation",["year_gap","currency"])
def test_accounting_models_require_consecutive_same_currency_fiscal_years(mutation):
    extras=dict(operating_cashflow=15,long_term_debt=15,gross_profit=35,sga=10,receivables=10,ppe=30,retained_earnings=20)
    rows=[annual(2025,**extras),annual(2024,**extras)]
    measured=financial_diagnostics(rows,120)
    assert "beneish_m" in measured["metrics"] and "piotroski_f_proxy" in measured["metrics"]
    if mutation=="year_gap":rows[1]["period"]="2023-12-31"
    else:rows[1]["currency"]="EUR"
    blocked=financial_diagnostics(rows,120)
    assert "beneish_m" not in blocked["metrics"] and "piotroski_f_proxy" not in blocked["metrics"]
    assert blocked["annual_comparison_available"] is False
    assert blocked["metrics"]["cfo_net_income"]==1.5
