"""Source degradation, annual cohort, units and dated forecast contracts."""
from dataclasses import replace
from datetime import datetime,timezone,timedelta
import math

import numpy as np
import pytest

from data.company_data import load_company_data,quote_quality,same_report,historical_beta
from data.fetcher import DataFetcher,FetchResult,assumptions_from_snapshot
from data.forecast_inputs import annual_forecasts
from data.hub_api import HubMarketClient,normalize_statements
from data.free_sources import PublicDataClient
from valuation.models import DCFAssumptions


def annual(year,revenue=100,**kwargs):
    return dict(period=f"{year}-12-31",currency="USD",fiscal_label=str(year),report_type="industrial",source="test reported",values={k:dict(value=v,period=f"{year}-12-31",currency="USD",unit="shares" if k.endswith("shares") else "currency") for k,v in dict(revenue=revenue,ebit=20,assets=100,equity=40,net_income=10,depreciation=4,capex=6,cash=10,debt=20,current_assets=40,current_liabilities=20,current_debt=5,basic_shares=10,**kwargs).items()})


def bundle(rows,quote_time=None):
    return dict(status="OK",listing=dict(symbol="TEST",instrumentId=1,listingId=2,name="Test",currency="USD",mic="XNAS",quote=dict(lastPrice=12.,asOf=quote_time or datetime.now(timezone.utc).isoformat())),statements=rows,sources=[],estimates={},history={"bars":[]})


def test_yahoo_unavailable_is_completed_with_real_hub_cohort_not_zero(monkeypatch):
    monkeypatch.setattr(DataFetcher,"fetch",lambda *a,**k:FetchResult("TEST",warnings=["Yahoo unavailable"]))
    monkeypatch.setattr(HubMarketClient,"bundle",lambda *a,**k:bundle([annual(2025),annual(2024,80)]))
    s=load_company_data("TEST")
    assert s.data["price"]==12
    assert s.data["fundamentals"]["revenue_growth"]==pytest.approx(.25)
    assert s.data["fundamentals"].get("beta") is None
    assert s.confidence<=.6  # weighted annual shares are labelled as a proxy
    with pytest.raises(ValueError,match="beta"):
        assumptions_from_snapshot(s,erp=.02,risk_free_rate=.03)


def test_stale_source_does_not_become_fresh_by_loading_it_again(monkeypatch):
    old=datetime.now(timezone.utc)-timedelta(days=30)
    payload=dict(price=12.,currency="USD",company="Test",fundamentals=dict(shares=10,beta=1),statements=[annual(2025),annual(2024,80)],quote_metadata=dict(quote_time=old.timestamp()))
    monkeypatch.setattr(DataFetcher,"fetch",lambda *a,**k:FetchResult("TEST",payload,"STALE",.2,old.isoformat()))
    monkeypatch.setattr(HubMarketClient,"bundle",lambda *a,**k:dict(status="UNAVAILABLE",sources=[]))
    s=load_company_data("TEST")
    assert s.status=="STALE" and s.confidence==.2
    assert s.data["quote_quality"]["as_of"]==old.isoformat()


def test_quote_timestamp_safety_and_fiscal_alias_need_independent_anchors():
    now=datetime.now(timezone.utc)
    assert quote_quality(dict(quote_time=(now+timedelta(hours=1)).timestamp()),now)["status"]=="INVALID"
    assert quote_quality({},now)["status"]=="UNVERIFIED_TIME"
    a=annual(2025);b=annual(2025)
    a["period"]="2025-12-27"
    assert same_report(a,b)
    b["values"]["assets"]["value"]+=1
    assert not same_report(a,b)


def test_hub_units_unreported_future_and_incomplete_arrays_are_not_invented():
    response=dict(data=dict(period="FY",reportType="industrial",periods=[dict(periodEnd="2025-12-31",valueCurrency="USD"),dict(periodEnd="2099-12-31",valueCurrency="USD")],rows=[dict(code="total_revenue",unit="money",values=[100,200],sources=["primary"]),dict(code="ebit",unit="percent",values=[.2,.3]),dict(code="short_term_debt",unit="money",values=[4,5])]),source="public")
    rows=normalize_statements({"IS":response})
    assert len(rows)==1 and rows[0]["values"]["revenue"]["value"]==100
    assert "ebit" not in rows[0]["values"] and "current_debt" not in rows[0]["values"]
    assert rows[0]["values"]["revenue"]["provider_origin"]=="primary"


def test_forecasts_use_dated_consecutive_consensus_in_matching_currency_only():
    model=DCFAssumptions(currency="USD",revenue0=100,n_years=5,growth=[.25]*5,ebit_margin=[.2]*5)
    estimates=dict(currency="USD",fields=[dict(code="revenue",unit="money",points=[dict(fiscalLabel="2026",isReported=False,estimateDate="2026-01-01",estCount=5,estMedian=120),dict(fiscalLabel="2028",isReported=False,estimateDate="2026-01-01",estCount=5,estMedian=160)])])
    from datetime import date
    for point in estimates['fields'][0]['points']:point['estimateDate']=date.today().isoformat()
    data=dict(statements=[annual(2025),annual(2024,80)],consensus_estimates=estimates)
    r=annual_forecasts(model,data,8)
    assert len(r.growth)==len(r.da_forecast)==8
    assert r.growth[0]==pytest.approx(.2) and data["forecast_basis"]["consensus_years_used"]==1
    data["consensus_estimates"]["currency"]="EUR"
    r=annual_forecasts(model,data,8)
    assert r.growth[0]==pytest.approx(.25) and data["forecast_basis"]["consensus_years_used"]==0


def test_constant_history_calibration_stays_finite_and_gaps_do_not_become_annual():
    data=dict(statements=[annual(year,100) for year in range(2025,2013,-1)])
    annual_forecasts(DCFAssumptions(currency="USD",revenue0=100),data,8)
    assert np.isfinite(data["dcf_driver_calibration"]["correlation"]).all()
    assert len(data["dcf_driver_calibration"]["periods"])==data["dcf_driver_calibration"]["observations"]
    gap=dict(statements=[annual(2025,200),annual(2023,100)])
    r=annual_forecasts(DCFAssumptions(currency="USD",revenue0=200,growth=[.1]),gap,8)
    assert r.growth[0]==pytest.approx(.1)


def test_ecb_continuous_quote_is_converted_to_effective_annual_capm(monkeypatch,tmp_path):
    today=datetime.now(timezone.utc).date().isoformat()
    class Response:
        text="TIME_PERIOD,OBS_VALUE\n"+today+",3.0\n"
        def raise_for_status(self):pass
    monkeypatch.setattr("data.free_sources.requests.get",lambda *a,**k:Response())
    value=PublicDataClient(tmp_path).risk_free("EUR")
    assert value["continuous_rate"]==.03 and value["rate"]==pytest.approx(math.expm1(.03))


def test_missing_vendor_beta_proxy_uses_aligned_returns_and_intercept(monkeypatch):
    import pandas as pd
    dates=pd.bdate_range("2025-01-01",periods=260,tz="UTC")
    market_returns=np.random.default_rng(6).normal(.0004,.01,len(dates)-1)
    market=np.r_[100,100*np.cumprod(1+market_returns)]
    asset=np.r_[80,80*np.cumprod(1+.0002+1.5*market_returns)]
    frame=pd.DataFrame({"Close":market},index=dates)
    class Ticker:
        def history(self,**kwargs):return frame
    monkeypatch.setattr("yfinance.Ticker",lambda symbol:Ticker())
    history=[dict(date=str(d)[:10],close=float(p)) for d,p in zip(dates,asset)]
    result=historical_beta(history,"USD")
    assert result["value"]==pytest.approx(1.5,rel=1e-10)
    assert result["observations"]==259 and result["benchmark"]=="^GSPC"
