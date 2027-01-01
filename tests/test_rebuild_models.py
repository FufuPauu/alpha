from datetime import date, datetime, timedelta, timezone
from math import exp

import numpy as np
import pytest

from finding_alphas.adapters.providers import Providers, sec_observations
from finding_alphas.adapters.http import SourceError
from finding_alphas.market_data.models import Observation
from finding_alphas.market_data.reconciliation import coherent_years
from finding_alphas.research.instruments import warrant
from finding_alphas.research.risk import daily_returns, empirical_tail, metrics, replay
from finding_alphas.research.valuation import ModelInputs, analytics, value_equity


def years():
    result = []
    for offset in range(6):
        annual = 1000-80*offset
        result.append(dict(period_end=f"{2026-offset}-09-30",balance="PASS",values=dict(
            revenue=annual,ebit=annual*.22,net_income=annual*.16,pretax_income=annual*.20,tax=annual*.04,
            cfo=annual*.24,capex=annual*.06,depreciation=annual*.05,debt=100,cash=50,
            current_debt_total=25,current_assets=annual*.35,current_liabilities=annual*.2,
            equity=annual*.6,common_equity=annual*.6,
        )))
    return result


def test_valuation_converts_all_cashflows_and_repeats_seed():
    result = value_equity(years(),40,40,ModelInputs())
    assert result["status"]=="COMPLETE"
    assert result["assumptions"]["working_capital_basis"]=="OBSERVED"
    assert result["scenarios"]["BASE"]["equity"]==result["scenarios"]["BASE"]["ev"]-50
    assert result["uncertainty"]["p10"] <= result["uncertainty"]["p50"] <= result["uncertainty"]["p90"]
    assert value_equity(years(),40,40,ModelInputs())==result


def test_fcff_uses_comparable_revenue_across_an_intervening_partial_statement():
    current, previous, *_ = years()
    partial = dict(period_end="2026-03-31", balance="MISSING", values={"assets": 500})
    result = value_equity([current, partial, previous], 40, 40, ModelInputs())
    assert result["status"] == "COMPLETE"
    assert result["assumptions"]["historical_growth"] == pytest.approx(1000/920-1)


def test_monte_carlo_floor_preserves_legacy_jobs_and_exposes_intervals():
    model = ModelInputs(simulations=1024, discount_rate=.035, terminal_growth=.025)
    simulation = value_equity(years(), 40, 40, model)["uncertainty"]
    assert simulation["draws"] == 10_000
    assert simulation["accepted"] < simulation["draws"]
    assert simulation["rejected"] == pytest.approx(1 - simulation["accepted"] / simulation["draws"])
    assert simulation["central_intervals"]["99"][0] < simulation["central_intervals"]["95"][0]
    assert simulation["central_intervals"]["99"][1] > simulation["central_intervals"]["95"][1]


def test_completed_bars_use_both_market_close_and_download_cutoff(monkeypatch):
    opened = datetime(2026, 11, 20, 14, 30, tzinfo=timezone.utc)
    closed = opened + timedelta(hours=6, minutes=30)
    previous = opened - timedelta(days=1)
    rows = {"timestamp": [int(previous.timestamp()), int(opened.timestamp())],
            "indicators": {"quote": [{"close": [100, 110]}], "adjclose": [{"adjclose": [100, 110]}]}}
    meta = {"exchangeTimezoneName": "America/New_York", "currency": "USD", "currentTradingPeriod": {
        "regular": {"start": int(opened.timestamp()), "end": int(closed.timestamp())}}}
    provider = Providers(None)
    for retrieved, cutoff, expected in (
        (opened, closed, [100]), (closed, opened, [100]), (closed, closed, [100, 110]),
    ):
        monkeypatch.setattr(provider, "chart", lambda *args, **kwargs: (rows, meta, "fixture", retrieved))
        prices, source = provider.history("AAPL", "2y", as_of=cutoff)
        assert [row["close"] for row in prices] == expected
        assert source["completed_sessions_only"]


def test_yahoo_chart_recovers_on_a_second_endpoint_without_changing_the_listing():
    retrieved = datetime(2026,12,2,15,tzinfo=timezone.utc)

    class HttpFixture:
        calls = []

        def get(self,provider,url,**kwargs):
            self.calls.append(url)
            if "query1." in url:
                raise SourceError(provider,"ConnectTimeout",retry_after=30)
            from types import SimpleNamespace
            return SimpleNamespace(retrieved_at=retrieved,json=lambda:{
                "chart":{"result":[{"meta":{"symbol":"NXT.MC"}}]}})

    http = HttpFixture()
    _,meta,source,stamp = Providers(http).chart("NXT.MC")
    assert meta["symbol"]=="NXT.MC" and stamp==retrieved
    assert len(http.calls)==2 and "query2.finance.yahoo.com" in source


def test_tail_boundary_ties_and_missing_adjusted_close():
    assert empirical_tail(np.array([0, 0, .1, .1, .4]), .7) == pytest.approx((.1, .3))
    stamp = datetime(2026, 11, 16, tzinfo=timezone.utc)
    rows = [{"at": stamp + timedelta(days=offset), "adjusted_close": close}
            for offset, close in enumerate([100, None, 110, 121])]
    assert daily_returns(rows) == pytest.approx({date(2026, 11, 19): .10})
    risk = metrics([-.1, .2] + [0.] * 28)
    assert risk["mean_recovery_sessions"] == 2
    assert risk["open_drawdown_sessions"] == 0


def test_roiic_and_conversion_require_consecutive_fiscal_years():
    complete = analytics(years(),2000)
    assert complete["roiic_5y"] is not None
    assert abs(complete["fcf_conversion"]-1.125)<1e-10
    gap = years()
    del gap[2]
    missing = analytics(gap,2000)
    assert missing["roiic_5y"] is None and missing["fcf_conversion"] is None


def test_sec_availability_and_separate_balance_observations():
    tag = "RevenueFromContractWithCustomerExcludingAssessedTax"
    filing = {"start":"2024-01-01","end":"2024-12-31","val":200,"form":"10-K","accn":"sample"}
    payload = {"facts":{"us-gaap":{tag:{"units":{"USD":[filing | {"filed":"2025-02-15"}]}}}}}
    assert not sec_observations(payload,date(2025,2,1),"official")
    facts = sec_observations(payload,date(2025,3,1),"official")
    assert facts[0].published_on==date(2025,2,15)
    for metric,value in [("assets",1000),("liabilities",600),("common_equity",350),("minorities",50)]:
        facts.append(Observation(metric,value,"USD",date(2024,12,31),None,date(2025,2,15),
                                 "official","sample","us-gaap",metric))
    row = coherent_years(facts,"USD")[0]
    assert row["values"]["equity"]==400
    assert row["balance"]=="PASS"
    assert coherent_years(facts[:-1],"USD")[0]["balance"]=="MISSING"


def test_official_fiscal_period_reconciles_a_vendor_date_alias():
    facts = []
    for metric,value in [("revenue",100),("assets",120),("cfo",40)]:
        facts.append(Observation(metric,value,"USD",date(2025,9,27),None,date(2025,11,1),"sec","filing","us-gaap",metric))
    for metric,value in [("revenue",100),("assets",120),("cfo",40),("debt",13)]:
        facts.append(Observation(metric,value,"USD",date(2025,9,30),None,None,"vendor",None,"yahoo",metric))
    rows = coherent_years(facts,"USD")
    assert len(rows)==1 and rows[0]["period_end"]=="2025-09-27"
    assert rows[0]["values"]["debt"]==13
    assert rows[0]["observations"]["debt"]["period_end"]=="2025-09-30"


def test_replay_uses_next_close_and_preserves_benchmark():
    first = date(2024,1,1)
    dates = [first+timedelta(days=i) for i in range(100)]
    prices = {"A":dict(zip(dates,[100*1.005**i for i in range(100)])),
              "B":dict(zip(dates,[100*1.001**i for i in range(100)]))}
    actual = replay(prices,10,1,0)
    assert actual["curve"][0]["date"]==dates[12].isoformat()
    assert abs(actual["curve"][0]["strategy"]-1.005)<1e-10
    assert actual["curve"][-1]["strategy"]>actual["curve"][-1]["benchmark"]


def test_warrant_european_parity_and_american_exercise():
    model = dict(spot=100,strike=105,years=1,volatility=.25,rate=.04,dividend=0,parity=2,fx=1.2)
    call = warrant(**model,side="CALL",exercise="EUROPEAN")
    put = warrant(**model,side="PUT",exercise="EUROPEAN")
    american = warrant(**model,side="PUT",exercise="AMERICAN")
    assert abs(call["theoretical"]-put["theoretical"]-.6*(100-105*exp(-.04)))<1e-10
    assert american["theoretical"]>=put["theoretical"]
