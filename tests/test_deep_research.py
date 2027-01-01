from copy import deepcopy
from datetime import date,datetime,timedelta,timezone
from uuid import uuid4

import numpy as np
import pytest

from finding_alphas.portfolio.policy import evaluate
from finding_alphas.portfolio.adaptive_policy import BANDS,value_trap_assessment
from finding_alphas.portfolio.replay import replay_manager
from finding_alphas.research.long_value import long_value,investment_review
from finding_alphas.research.tail_lab import robust_tail
from finding_alphas.research.world_validation import historical_audit,validation_window,validate_dataset,compare_curves
from finding_alphas.research.valuation import value_equity,ModelInputs
from test_rebuild_models import years
from test_rebuild_integration import services,sample


def healthy():
    s=sample(uuid4())|dict(annual=years(),reporting_currency="EUR")
    s["metrics"].update(roic=.20,net_debt_to_ebitda=1,interest_coverage=8,free_cash_flow=100,
        net_income=80,price_earnings=11,fcf_conversion=1.25)
    s["valuation"]["uncertainty"]["relative_interval_width"]=.30
    return s


def value_style(result):return next(r for r in result["strategies"] if r["strategy"]=="VALUE")


def test_dynamic_bands_can_accept_quality_rejected_by_inherited_fixed_7pe_2conversion():
    s=healthy();filters=dict(max_price_earnings=7,min_fcf_conversion=2)
    dynamic=value_style(evaluate(s,filters));fixed=value_style(evaluate(s,filters|dict(adaptive_thresholds=False)))
    assert not fixed["eligible"] and dynamic["eligible"]
    for c in dynamic["adaptation"]["changes"]:assert c["band"][0]<=c["effective"]<=c["band"][1]
    assert not dynamic["adaptation"]["trade_count_used"]


def test_unknown_quality_does_not_relax_and_more_uncertainty_tightens_margin():
    s=healthy();s["annual"]=[]
    first=value_style(evaluate(s,{}))["adaptation"]
    assert not first["value_trap"]["relaxation_supported"]
    for c in first["changes"]:
        assert c["effective"]>=c["anchor"] if c["field"].startswith("min_") else c["effective"]<=c["anchor"]
    s=healthy();a=value_style(evaluate(s,{}))["adaptation"]
    s["valuation"]["uncertainty"]["relative_interval_width"]=.9
    b=value_style(evaluate(s,{}))["adaptation"]
    get=lambda p:next(c["effective"] for c in p["changes"] if c["field"]=="min_margin_of_safety")
    assert get(b)>get(a)


def test_extra_relief_opens_a_near_miss_with_observed_cash_quality():
    s = healthy()
    s["metrics"]["fcf_conversion"] = 1.17
    result = value_style(evaluate(s,dict(max_price_earnings=7,min_fcf_conversion=2)))
    change = next(row for row in result["adaptation"]["changes"] if row["field"]=="min_fcf_conversion")
    old_threshold = change["anchor"]+.50*(.50*result["adaptation"]["stress"]-.25*result["adaptation"]["quality"])
    assert change["effective"]<=s["metrics"]["fcf_conversion"]<old_threshold
    assert 0<change["extra_quality_relief"]<=.065 and result["eligible"]


def test_cheap_positive_earnings_do_not_waive_persistent_negative_cash_or_refinancing_trap():
    s=healthy();s["metrics"].update(net_debt_to_ebitda=6,interest_coverage=.8,price_earnings=2)
    for row in s["annual"][:2]:row["values"].update(cfo=10,capex=50)
    s["valuation"]["upside"]=10
    result=evaluate(s,{})
    assert not result["eligible"]
    assert {"REFINANCING_AND_INTEREST_COVERAGE_TRAP","PERSISTENT_EARNINGS_WITHOUT_FREE_CASH"}<=set(result["adaptation"]["value_trap"]["vetoes"])


def test_user_bands_can_narrow_but_not_enlarge_expert_domain_and_clock_must_be_causal():
    s=healthy();result=value_style(evaluate(s,dict(adaptive_bounds={"VALUE":{"max_price_earnings":[14,20]}})))
    c=next(c for c in result["adaptation"]["changes"] if c["field"]=="max_price_earnings")
    assert c["band"]==[14,20]
    with pytest.raises(ValueError):evaluate(s,dict(adaptive_bounds={"VALUE":{"max_price_earnings":[30,40]}}))
    s["macro_context"]=dict(point_in_time_verified=True,available_at="2099-01-01T00:00:00+00:00",risk_pressure=1)
    assert not evaluate(s,{})["adaptation"]["macro_used"]


def valued():
    s=healthy();s["valuation"]=value_equity(s["annual"],100,20,ModelInputs(simulations=128))
    return s


def test_joint_long_value_is_reproducible_nonnegative_and_does_not_consume_future_macro():
    s=valued();first=long_value(s,draws=512)
    assert first["status"]=="ASSUMPTION_CONDITIONAL_RESEARCH" and first["horizon_years"]==15
    assert not first["operational"] and min(first["value_per_share"].values())>=0
    assert len(first["scenario_losses"])==4
    future=long_value(s,macro=dict(point_in_time_verified=True,available_at="2099-01-01",risk_pressure=1),draws=512)
    assert not future["macro_used"] and first["value_per_share"]==future["value_per_share"]
    assert first["value_per_share"]==long_value(s,draws=512)["value_per_share"]
    s["as_of"]="2026-11-26T08:45:00+00:00"
    offset=long_value(s,macro=dict(point_in_time_verified=True,available_at="2026-11-26T09:44:00+01:00",risk_pressure=.8),draws=512)
    assert offset["macro_used"]


def test_wasserstein_bound_tightens_with_radius_and_does_not_fake_an_extreme_fit():
    r=np.random.default_rng(8).normal(0,.01,(200,2));w=[.1,.1]
    first=robust_tail(r,w,radius=0);second=robust_tail(r,w,radius=.001)
    assert second["wasserstein_cvar_upper_bound"]>first["wasserstein_cvar_upper_bound"]
    assert second["extreme_value"]["status"]=="INSUFFICIENT_EXTREME_EXCEEDANCES"
    assert second["entropic_var_upper_bound"]>=second["empirical_cvar"]-1e-6


def test_argument_graph_distinguishes_calculated_facts_from_unread_document_hypotheses():
    s=valued();review=investment_review(s)
    assert review["arguments"] and review["thesis_support"]>=1
    assert all(a["source_snapshot_id"]==s["id"] and a["fields"] for a in review["arguments"])
    assert all(h["status"]=="UNRESOLVED_REQUIRES_DOCUMENT_CONTENT" for h in review["hypotheses"])


def test_macro_public_download_is_only_available_from_real_receipt_never_backdated(monkeypatch):
    from finding_alphas.research import macro_brain as module
    from finding_alphas.adapters.http import Packet
    stamp=datetime(2026,1,10,12,tzinfo=timezone.utc)
    monkeypatch.setattr(module,"now",lambda:stamp)
    monkeypatch.setattr(module,"macro_vintage",lambda *a,**k:dict(status="FRED_API_KEY_NOT_CONFIGURED"))
    class Public:
        calls=0
        def get(self,provider,url,**kwargs):
            self.calls+=1;series=kwargs["params"]["id"]
            value = 105 if series=="CP0000ESM086NEST" else 103
            dates = f"2025-01-01,100\n2026-01-01,{value}"
            if series=="DCOILBRENTEU":
                dates = "2025-12-01,83"
            return Packet(f"observation_date,{series}\n{dates}\n".encode(),stamp+timedelta(seconds=1))
    source=Public();current=module.macro_evidence(source,as_of=stamp)
    assert current["point_in_time_verified"] and not current["historical_vintage_verified"]
    assert datetime.fromisoformat(current["available_at"])>stamp
    from finding_alphas.research.qualitative import transmission_context
    company = dict(country="ES",country_basis="LISTING_MARKET",exchange="MCE",company={"country":"United States"},
                   metrics={"operating_margin":.08},macro_context=current)
    assert module.company_macro(company,as_of=stamp) is None
    received = stamp+timedelta(seconds=1)
    geography = module.company_macro(company,as_of=received)
    assert geography["market_country"]=="ES" and geography["issuer_country"]=="United States"
    assert [row["series"] for row in geography["market_indicators"]]==["CP0000ESM086NEST","CP0000EZCCM086NEST","ECBDFR"]
    brent = geography["global_indicators"][0]
    assert brent["status"]=="STALE" and brent["value"] is None and brent["observed_on"]=="2025-12-01"
    chains = transmission_context(company,as_of=received)["chains"]
    assert chains[0]["macro_field"]=="CP0000ESM086NEST" and chains[0]["macro_value"]==pytest.approx(.05)
    unlisted = company | dict(country_basis="ISSUER_DOMICILE",exchange=None)
    assert module.company_macro(unlisted,as_of=received)["market_indicators"]==[]
    assert not transmission_context(unlisted,as_of=received)["chains"]
    source.calls=0;old=module.macro_evidence(source,as_of=stamp-timedelta(days=100))
    assert not old["point_in_time_verified"] and source.calls==0


def test_replay_handles_over_3000_sessions_and_reports_truncation_instead_of_certifying():
    begin=date(2011,1,1);prices={str(begin+timedelta(days=i)):100 for i in range(3900)}
    market={"A":dict(execution_prices=prices,research_prices=prices,execution_basis="AS_TRADED",corporate_actions_complete=True)}
    full=replay_manager([],market,universe_verified=True)
    assert full["sessions_replayed"]==3900 and not full["truncated"]
    short=replay_manager([],market,universe_verified=True,max_sessions=2000)
    assert short["truncated"] and not short["execution_inputs_verified"]


def test_explicit_review_calendar_survives_a_change_of_replay_start_date():
    start=date(2020,1,1)
    days=[str(start+timedelta(days=i)) for i in range(120)]
    prices=dict.fromkeys(days,100.)
    market={"A":dict(execution_prices=prices,research_prices=prices)}
    reviews=days[::21]
    full=replay_manager([],market,review_dates=reviews)
    partial=replay_manager([],market,start=days[31],review_dates=reviews)
    assert full["decision_audit"]["SCHEDULED_REVIEWS"]==len(reviews)
    assert partial["decision_audit"]["SCHEDULED_REVIEWS"]==len([d for d in reviews if d>=days[31]])
    assert partial["review_schedule_basis"]=="EXPLICIT_DATES"


def test_current_snapshots_and_survivor_prices_cannot_certify_15_year_world_validation():
    start,end=validation_window(date(2026,11,25))
    assert start==date(2011,11,25)
    p=dict(snapshots=[healthy()],market={},benchmark={str(end):100},benchmark_metadata=dict(kind="ETF_TRACKING_PROXY"))
    registered=[]
    result=validate_dataset(p,end=end,register=lambda identity,protocol:registered.append(identity))
    assert registered and result["manager_wins"] is None and not result["operational"]
    blockers=result["audit"]["blockers"]
    assert "HISTORICAL_UNIVERSE_AND_DELISTINGS_MISSING" in blockers
    assert "NO_FUNDAMENTAL_DECISIONS_AT_BEGINNING_OF_WINDOW" in blockers
    assert "OFFICIAL_MSCI_WORLD_SERIES_MISSING_PROXY_ONLY" in blockers


def test_comparison_can_fail_a_losing_manager_and_uses_identical_dates():
    start=date(2011,1,1);days=[str(start+timedelta(days=i)) for i in range(800)]
    curve=[dict(date=d,net_nav_cents=1000000*(1.0001**i)) for i,d in enumerate(days)]
    benchmark={d:100*(1.0003**i) for i,d in enumerate(days)}
    result=compare_curves(curve,benchmark,bootstrap=200)
    assert not result["positive_lower_bound"] and result["strategy"]["cagr"]<result["benchmark"]["cagr"]
    assert result["observations"]==800


def test_comparison_reports_risk_adjusted_returns_and_rejects_hidden_bankruptcy():
    from finding_alphas.research.world_validation import trade_statistics

    start=date(2020,1,1)
    days=[str(start+timedelta(days=i)) for i in range(400)]
    prices=100*np.cumprod(1+np.tile([.01,-.005],200))
    curve=[dict(date=day,net_nav_cents=float(price)) for day,price in zip(days,prices)]
    benchmark=dict(zip(days,prices))
    result=compare_curves(curve,benchmark,bootstrap=200,risk_free_annual=.02)
    assert result["strategy"]["sharpe"] is not None
    assert result["strategy"]["sharpe"] < compare_curves(curve,benchmark,bootstrap=200)["strategy"]["sharpe"]
    assert result["information_ratio"] is None
    curve[10]["net_nav_cents"]=0
    with pytest.raises(ValueError,match="NAV"):
        compare_curves(curve,benchmark,bootstrap=200)
    events=[dict(kind="SELL",realized_pnl_cents=1000,incremental_reserve_cents=200,fees_cents=100),
            dict(kind="SELL",realized_pnl_cents=-400,fees_cents=100)]
    trades=trade_statistics(events)
    assert trades["hit_rate"]==.5 and trades["profit_factor"]==2.
    assert trades["net_realized_eur"]==4.


def test_calendar_year_returns_include_the_change_from_previous_year_end():
    from finding_alphas.research.world_validation import trade_statistics

    start=date(2019,1,1)
    curve=[dict(date=str(start+timedelta(days=i)),net_nav_cents=100. if i<365 else 110.)
           for i in range(500)]
    benchmark={r["date"]:r["net_nav_cents"] for r in curve}
    result=compare_curves(curve,benchmark,bootstrap=200)
    assert result["annual_returns"]["2020"]["strategy"]==pytest.approx(.1)
    assert trade_statistics([])["hit_rate"] is None


def test_winning_last_five_years_cannot_pass_if_full_fifteen_years_lose(monkeypatch):
    import finding_alphas.portfolio.replay as replay_module
    start,end=validation_window(date(2026,11,25));days=[];day=start
    while day<=end:
        if day.weekday()<5:days.append(str(day))
        day+=timedelta(days=1)
    cut=str(end.replace(year=end.year-5));wealth=1000000.;curve=[];benchmark={}
    for i,d in enumerate(days):
        wealth*=1.0001 if d<cut else 1.0003
        curve.append(dict(date=d,net_nav_cents=wealth));benchmark[d]=100*1.0002**i
    s=healthy();s.update(as_of=str(start)+"T00:00:00+00:00",annual=[])
    s["selection_evidence"]=dict(available_at=s["as_of"])
    packet=dict(snapshots=[s],market={"A":dict(execution_basis="AS_TRADED",corporate_actions_complete=True)},
        benchmark=benchmark,benchmark_metadata=dict(index="MSCI_WORLD_NET_RETURN",kind="OFFICIAL_INDEX",currency="EUR",source="fixture",sha256="fixture"),
        universe_manifest=dict(source="fixture",sha256="fixture",membership_intervals={"A":[dict(start=str(start),end=str(end))]},
            delistings_included=True,coverage_start=str(start),coverage_end=str(end)),macro_manifest=dict(vintages=[str(start)],source="fixture"))
    monkeypatch.setattr(replay_module,"replay_manager",lambda *a,**k:dict(curve=curve,execution_inputs_verified=True,truncated=False))
    result=validate_dataset(packet,end=end)
    assert result["holdout"]["positive_lower_bound"]
    assert result["comparison"]["strategy"]["cagr"]<result["comparison"]["benchmark"]["cagr"]
    assert result["manager_wins"] is False


def test_deep_endpoints_only_enqueue_background_research(services):
    client,service=services
    before=service.db.all("SELECT * FROM paper_event")
    assert client.get("/api/portfolio/deep-research").json()==dict(report=None)
    assert client.get("/api/portfolio/world-validation").json()==dict(report=None)
    assert client.get("/api/portfolio/adaptive-policy").json()["enabled"] is True
    queued=client.post("/api/portfolio/deep-research",json={})
    assert queued.status_code==202
    assert service.db.one("SELECT kind FROM job WHERE id=%s",(queued.json()["id"],))["kind"]=="deep_research"
    assert service.db.all("SELECT * FROM paper_event")==before
