from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path

import pytest

from finding_alphas.market_data.depth import PriceBook,coverage,event_timestamp
from finding_alphas.adapters.quant_integrations import validate_tradingview,run_engine,INTEGRATION_PYTHON
from finding_alphas.research.mining_validation import outer_test_gate
from test_rebuild_integration import services


def event(seq,kind="snapshot",updates=None):
    return dict(channel="l2_data",sequence_num=seq,events=[dict(type=kind,product_id="BTC-USD",
        updates=updates if updates is not None else [dict(side="bid",price_level="100",new_quantity="3",event_time="2026-01-01T12:00:00Z"),
            dict(side="offer",price_level="102",new_quantity="1",event_time="2026-01-01T12:00:00Z")])])


def test_depth_sequence_freshness_and_microprice_never_imply_global_equity_liquidity():
    at=datetime(2026,1,1,12,tzinfo=timezone.utc);book=PriceBook("BTC-USD")
    book.apply(event(10),observed_at=at)
    good=book.report(clock=at)
    assert good["fresh"] and good["features"]["microprice"]==101.5
    assert good["features"]["imbalance10"]==.5
    assert not good["execution_eligible"] and "CRYPTO_NOT_EQUITY" in good["scope"]
    assert not book.report(clock=at+timedelta(seconds=6))["fresh"]
    book.apply(event(11,"update"),observed_at=at+timedelta(seconds=85))
    clock = at+timedelta(seconds=86)
    assert not book.report(clock=clock)["fresh"]
    verified = book.report(clock=clock,venue_clock=at+timedelta(seconds=1))
    assert verified["fresh"] and verified["local_clock_offset_seconds"]==85
    book.apply(event(13,"update"),observed_at=at)
    assert not book.valid and "GAP" in book.reason
    assert not book.report(clock=at)["features"]
    book.apply(event(14,"update"),observed_at=at)
    assert not book.valid
    book.apply(event(15),observed_at=at)
    assert book.report(clock=at)["fresh"]


def test_depth_deletes_levels_and_rejects_crossed_or_overcapacity_books():
    at=datetime(2026,1,1,12,tzinfo=timezone.utc);book=PriceBook("BTC-USD")
    book.apply(event(0),observed_at=at)
    book.apply(event(1,"update",[dict(side="bid",price_level="99",new_quantity="5"),
        dict(side="bid",price_level="100",new_quantity="0")]),observed_at=at)
    assert book.report(clock=at)["bids"]==[["99","5"]]
    book.apply(event(2,"update",[dict(side="bid",price_level="103",new_quantity="2")]),observed_at=at)
    assert not book.valid
    small=PriceBook("BTC-USD",max_levels=1);small.apply(event(0),observed_at=at)
    assert not small.valid
    assert not coverage()["universal_level4"]


def test_subscription_acknowledgement_is_part_of_transport_sequence():
    at=datetime(2026,1,1,12,tzinfo=timezone.utc);book=PriceBook("BTC-USD")
    book.apply(event(0),observed_at=at)
    book.apply(dict(channel="subscriptions",sequence_num=1,events=[]),observed_at=at)
    book.apply(event(2,"update",[]),observed_at=at)
    assert book.valid and book.sequence==2 and book.report(clock=at)["fresh"]
    assert event_timestamp("2026-01-01T12:00:00.12345Z").microsecond==123450
    assert event_timestamp("2026-01-01T12:00:00.123456789Z").microsecond==123456


@pytest.mark.skipif(not INTEGRATION_PYTHON.is_file(),reason="Optional isolated engines not installed")
def test_real_isolated_libraries_normalize_volatility_and_keep_finrl_in_shadow():
    import numpy as np
    from datetime import date
    n=260
    dates=[str(date(2020,1,1)+timedelta(days=i)) for i in range(n)]
    path=100*np.exp(np.cumsum(.01*np.sin(np.arange(n)),axis=0))
    packet=dict(dates=dates,benchmark=path.tolist(),prices={"A":path.tolist()},steps=256)
    gs=run_engine("gs_quant",packet)
    assert gs["status"]=="OFFLINE_ANALYTICS_COMPUTED" and not gs["operational"]
    expected=np.std((path[1:]/path[:-1]-1)[-63:],ddof=1)*np.sqrt(252)
    assert gs["metrics"]["A"]["volatility63"]==pytest.approx(expected)
    packet["prices"]={"A":[100.]*n,"B":[100.]*n}
    rl=run_engine("finrl",packet)
    assert rl["status"]=="FINRL_SHADOW_BENCHMARK" and not rl["operational"]
    assert rl["execution_lag_sessions"]==1 and rl["training_end"]<rl["test_start"]
    assert rl["test_return"]<=1e-10 and rl["artifact"]


def test_tradingview_research_cannot_be_promoted_to_execution_and_checks_bar_ranges():
    packet=dict(status="RESEARCH_DATA",execution_eligible=True,realtime_verified=True,
        candles=[dict(time=100,open=10,high=12,low=9,close=11)])
    result=validate_tradingview(packet)
    assert not result["execution_eligible"] and not result["realtime_verified"]
    invalid=deepcopy(packet);invalid["candles"][0]["high"]=8
    with pytest.raises(ValueError):validate_tradingview(invalid)
    duplicate=deepcopy(packet);duplicate["candles"]*=2
    with pytest.raises(ValueError):validate_tradingview(duplicate)


def test_outer_test_rejects_a_worse_meta_model_and_short_apparently_profitable_test():
    worse=outer_test_gate(1.01,1,[.01,.02,.015]*10,trials=1000)
    assert not worse["passed"] and "META_TEST_LOSS_NOT_BETTER_THAN_REFERENCE" in worse["reasons"]
    short=outer_test_gate(.5,1,[.01,.02,.015,.03],trials=1000)
    assert not short["passed"] and "INSUFFICIENT_NONOVERLAPPING_TEST_BLOCKS" in short["reasons"]


def test_external_job_keeps_book_untouched_and_validates_bounded_inputs(services,monkeypatch):
    from finding_alphas.research.integrations import run_integrations
    client,service=services
    before=service.db.all("SELECT * FROM paper_event")
    report=run_integrations(service.db)
    assert not report["operational"] and report["gs_quant"]["status"]=="INSUFFICIENT_PANEL"
    assert service.db.all("SELECT * FROM paper_event")==before
    assert client.get("/api/portfolio/quant-integrations").json()["report"]["dataset_id"]==report["dataset_id"]
    assert client.get("/api/portfolio/orderbook-coverage").status_code==200
    assert client.post("/api/portfolio/quant-integrations",json={"tradingview_symbol":"AAPL;rm"}).status_code==422
    assert client.post("/api/portfolio/quant-integrations",json={"book_symbol":"../../secrets"}).status_code==422
