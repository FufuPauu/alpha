"""Regression evidence for the 100-point checklist; not a live trading certificate."""
import numpy as np
import pandas as pd
import pytest

from alpha_generator.signals import build_research_panel
from backtesting.engine import BacktestEngine
from data_engine.market_data import MarketDataClient, MarketDataRequest
from data_engine.validator import DataValidator
from database.point_in_time import PointInTimeManager
from feature_factory.feature_builder import MomentumFactor
from portfolio_optimizer.optimizer import PortfolioOptimizer
from utils.math_utils import compute_drawdown
from validation.alpha_decay import AlphaDecayAnalyzer


def market(n=65):
    dates=pd.bdate_range("2023-01-02",periods=n,tz="UTC")
    rows=[]
    for j,name in enumerate(("A","B","C")):
        changes=.002*np.sin(np.arange(n)/3+j)+.0005*(j-1)
        prices=100*np.cumprod(1+changes)
        for date,price in zip(dates,prices):
            rows.append(dict(symbol=name,timestamp=date,open=price,high=price+1,low=price-1,close=price,volume=1000.))
    return pd.DataFrame(rows)


def panel(frame=None,horizon=1):
    source=market() if frame is None else frame
    factors=MomentumFactor(lookback=5).build(source)
    return build_research_panel(source,factors,horizon=horizon)


def test_forward_horizon_is_evaluation_only_and_latest_signal_is_retained():
    one,five=panel(horizon=1),panel(horizon=5)
    assert five.timestamp.max()==market().timestamp.max()
    assert five.loc[five.timestamp==five.timestamp.max(),"target"].isna().all()
    assert not one.target.equals(five.target)
    first=BacktestEngine().run(one,cost_bps=3)
    second=BacktestEngine().run(five,cost_bps=3)
    np.testing.assert_allclose(first.daily_returns,second.daily_returns,atol=1e-14)
    assert first.daily_dates==second.daily_dates
    with pytest.raises(ValueError,match="Overlapping"):
        BacktestEngine().run(five.drop(columns="strategy_return"))


def test_execution_requires_prior_completed_bar_and_preserves_prefix():
    source=market();full=panel(source)
    cutoff=source.timestamp.unique()[40]
    truncated=panel(source[source.timestamp<=cutoff])
    a=BacktestEngine().run(full,liquidate_at_end=False)
    b=BacktestEngine().run(truncated,liquidate_at_end=False)
    np.testing.assert_allclose(a.daily_returns[:len(b.daily_returns)],b.daily_returns,atol=1e-14)
    assert a.daily_dates[:len(b.daily_dates)]==b.daily_dates
    changed=full.copy();shock=full.timestamp.unique()[15]
    changed.loc[(changed.timestamp==shock)&(changed.symbol=="A"),"signal"]+=100
    shocked=BacktestEngine().run(changed,liquidate_at_end=False)
    starts=sorted(full.loc[full.strategy_return.notna(),"timestamp"].unique())
    idx=starts.index(shock)
    np.testing.assert_allclose(a.daily_returns[:idx+1],shocked.daily_returns[:idx+1],atol=1e-14)
    assert a.daily_returns[idx+1]!=pytest.approx(shocked.daily_returns[idx+1])
    with pytest.raises(ValueError,match="completed-bar"):
        BacktestEngine().run(full,execution_lag=0)


def test_future_target_cannot_change_portfolio_and_risk_is_cutoff_limited():
    full=panel();initial=PortfolioOptimizer().optimize(full,top_n=2,max_weight=.3)
    changed=full.copy();changed["target"]=1e9
    revised=PortfolioOptimizer().optimize(changed,top_n=2,max_weight=.3)
    assert initial==revised
    assert initial.expected_return is None
    assert initial.risk is not None and initial.risk>0
    assert initial.cash_weight==pytest.approx(.4)
    assert max(initial.weights.values())<=.3
    # Future prices with unavailable signals cannot enter trailing risk either.
    future=full[full.timestamp==full.timestamp.max()].copy()
    future["timestamp"]+=pd.Timedelta(days=30);future["signal"]=np.nan;future["close"]*=10
    assert PortfolioOptimizer().optimize(pd.concat([full,future]),top_n=2,max_weight=.3)==initial


def test_turnover_includes_weight_drift_and_pnl_cost_attribution_reconciles():
    dates=pd.bdate_range("2024-01-01",periods=4,tz="UTC")
    frame=pd.DataFrame([dict(symbol=name,timestamp=date,signal=score,target=ret,
            strategy_return=ret,return_end=date+pd.offsets.BDay(1))
        for date in dates for name,score,ret in (("A",1.,.1),("B",-1.,-.1))])
    result=BacktestEngine().run(frame,cost_bps=0,liquidate_at_end=False)
    # Starts flat. Repeated target weights still require rebalancing after returns.
    assert result.daily_returns==pytest.approx([0,.1,.1,.1])
    assert result.turnover==pytest.approx((1+2*(.5-.5*.9/1.1))/4)
    paid=BacktestEngine().run(frame,cost_bps=10,borrow_bps_per_year=100)
    total_return=np.prod(1+np.asarray(paid.daily_returns))-1
    assert sum(paid.per_asset_gross_pnl.values())-paid.total_cost==pytest.approx(total_return,abs=1e-14)
    assert paid.total_cost>0


def test_drawdown_includes_initial_capital_and_undefined_metrics_stay_unavailable():
    assert compute_drawdown(pd.Series([-.2,.1]))==pytest.approx(-.2)
    assert compute_drawdown(pd.Series([-.2,.25]))==pytest.approx(-.2)
    for invalid in ([np.nan],[np.inf],[-1.01]):
        with pytest.raises(ValueError):compute_drawdown(pd.Series(invalid))
    flat=panel();flat["signal"]=0
    result=BacktestEngine().run(flat)
    assert result.sharpe is None and result.sharpe_hac is None and result.ic is None
    small=panel().sort_values("timestamp").groupby("symbol").head(1)
    assert BacktestEngine().run(small).sharpe_hac is None


def test_held_asset_gaps_and_duplicate_rows_fail_instead_of_inventing_prices():
    frame=panel();cut=sorted(frame.timestamp.unique())[10]
    broken=frame[~((frame.timestamp==cut)&(frame.symbol=="A"))]
    with pytest.raises(ValueError,match="held-asset"):
        BacktestEngine().run(broken)
    internal=frame.copy();internal.loc[internal.timestamp==cut,"strategy_return"]=np.nan
    with pytest.raises(ValueError,match="complete return session"):
        BacktestEngine().run(internal)
    with pytest.raises(ValueError,match="Duplicate"):
        BacktestEngine().run(pd.concat([frame,frame.iloc[:1]]))
    with pytest.raises(ValueError):BacktestEngine().run(frame,cost_bps=np.inf)


@pytest.mark.parametrize("column,value",[("close",0),("high",np.inf),("low",np.nan),("high",1),("volume",-1)])
def test_equity_ohlcv_validation_fails_closed(column,value):
    frame=market(3);frame.loc[0,column]=value
    assert not DataValidator().validate(frame).is_valid
    with pytest.raises(ValueError):DataValidator().clean(frame)


def test_duplicate_ticker_case_timezone_and_missing_volume_are_explicit():
    frame=market(3);dup=frame.iloc[[0]].copy();dup["symbol"]="a"
    assert not DataValidator().validate(pd.concat([frame,dup])).is_valid
    naive=frame.copy();naive["timestamp"]=naive.timestamp.dt.tz_localize(None)+pd.Timedelta(hours=12)
    assert not DataValidator().validate(naive).is_valid
    missing=frame.copy();missing["volume"]=np.nan
    cleaned=DataValidator().clean(missing)
    assert cleaned.volume.isna().all()
    assert cleaned.attrs["validation_warnings"]
    daily=frame.copy();daily["timestamp"]=daily.timestamp.dt.tz_localize(None)
    assert DataValidator().validate(daily).is_valid
    assert DataValidator().clean(daily).timestamp.dt.tz is not None


@pytest.mark.parametrize("market_request",[
    MarketDataRequest(symbols=("A",),interval="1h"),
    MarketDataRequest(symbols=("CL=F",)),
    MarketDataRequest(symbols=("BTC-PERP",)),
    MarketDataRequest(symbols=("A","A")),
])
def test_daily_equity_research_does_not_claim_other_frequencies_or_futures(market_request):
    with pytest.raises(ValueError):MarketDataClient().fetch(market_request)


def test_momentum_missing_closes_are_not_forward_filled():
    source=market(8);source.loc[(source.symbol=="A")&(source.timestamp==source.timestamp.unique()[5]),"close"]=np.nan
    result=MomentumFactor(lookback=1).build(source)
    values=result[result.symbol=="A"].momentum
    assert values.iloc[5:7].isna().all()


def test_cross_sectional_ic_is_not_pooled_symbol_identity_or_a_half_life():
    rows=[dict(symbol=name,timestamp=date,signal=day,target=base)
          for date,day in zip(pd.date_range("2024-01-01",periods=12),range(12))
          for name,base in (("A",1.),("B",2.),("C",3.))]
    summary=AlphaDecayAnalyzer().analyze(pd.DataFrame(rows))
    assert summary["ic"] is None and summary["decay_rate"] is None and summary["ic_dates"]==0
    horizon=AlphaDecayAnalyzer().analyze(panel(horizon=5))
    assert [item["horizon_sessions"] for item in horizon["horizon_ic"]]==[1,5,10,20]


def test_snapshot_is_immutable_hash_verified_and_asof_uses_vintage(tmp_path):
    manager=PointInTimeManager(tmp_path)
    source=pd.DataFrame(dict(value=[1.,99.],available_at=["2024-01-02T09:00:00Z"]*2,
                             vintage_at=["2024-01-02T09:00:00Z","2024-06-01T09:00:00Z"]))
    saved=manager.save(source,"fundamentals",version="v1")
    assert saved.created_at.tzinfo is not None
    with pytest.raises(FileExistsError):manager.save(source,"fundamentals",version="v1")
    selected=manager.load("fundamentals",as_of="2024-02-01T00:00:00Z")
    assert selected.value.tolist()==[1.]
    with pytest.raises(ValueError,match="timezone"):manager.load("fundamentals",as_of="2024-02-01")
    with pytest.raises(ValueError):manager.save(source,"../escape")
    saved.path.write_bytes(saved.path.read_bytes()+b"corrupt")
    with pytest.raises(ValueError,match="checksum"):manager.load("fundamentals")


def test_snapshot_requires_publication_and_vintage_timezones_and_handles_write_lock(tmp_path):
    manager=PointInTimeManager(tmp_path)
    manager.save(pd.DataFrame(dict(available_at=["2024-01-01"],vintage_at=["2024-01-02"])),"naive")
    with pytest.raises(ValueError,match="timezones"):manager.load("naive",as_of="2024-02-01T00:00:00Z")
    manager.save(pd.DataFrame(dict(value=[1.])),"prices")
    with pytest.raises(ValueError,match="requires both"):manager.load("prices",as_of="2024-02-01T00:00:00Z")
    (tmp_path/"prices_v1.lock").write_text("writing")
    with pytest.raises(RuntimeError,match="in progress"):manager.load("prices")


def test_two_runs_at_same_clock_time_have_distinct_reproducible_artifacts(tmp_path,monkeypatch):
    import main
    monkeypatch.setattr(main,"utc_now",lambda:pd.Timestamp("2025-01-01T12:30:00Z").to_pydatetime())
    kwargs=dict(symbols=["A","B","C"],provider="synthetic",output_dir=tmp_path,verbose=False)
    first,second=main.run_pipeline(**kwargs),main.run_pipeline(**kwargs)
    assert first["timestamp"]==second["timestamp"]
    assert first["run_id"]!=second["run_id"]
    assert first["artifacts"]["summary_path"]!=second["artifacts"]["summary_path"]
    assert first["artifacts"]["alpha_path"]!=second["artifacts"]["alpha_path"]
    import json
    from pathlib import Path
    json.loads(Path(first["artifacts"]["summary_path"]).read_text(encoding="utf-8"))
    stored=pd.read_parquet(first["artifacts"]["alpha_path"])
    assert {"strategy_return","return_end","label_end","target_horizon"}<=set(stored)
    repeated=BacktestEngine().run(stored,cost_bps=5.)
    np.testing.assert_allclose(repeated.daily_returns,first["backtest"]["daily_returns"],atol=1e-14)
