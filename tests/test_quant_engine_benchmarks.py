from datetime import date, timedelta
import sys

import numpy as np
import pytest

from finding_alphas.adapters.quant_integrations import NAUTILUS_PYTHON, run_engine
from finding_alphas.db import Jsonb, now
from finding_alphas.research.external_replay import close_replay
from finding_alphas.research.quant_benchmarks import compare_allocations,technical_indicators,time_series_models
from finding_alphas.research.quant_panel import common_panel
from test_rebuild_integration import services


def test_common_panel_keeps_liquid_history_when_one_archive_has_disjoint_dates(monkeypatch):
    base = date(2020,1,1)
    through = base+timedelta(days=700)
    histories = {name:{base+timedelta(days=350+i):float(offset+i) for i in range(255)}
                 for name,offset in (("A",10),("B",20),("C",30))}
    histories["LONG_BUT_DISJOINT"] = {base+timedelta(days=i):100. for i in range(330)}
    histories["A"][through] = 9000.
    native = common_panel(histories,through=through)
    assert native[0]==["A","B","C"] and len(native[1])==255 and native[2][-1,0]==264
    monkeypatch.setitem(sys.modules,"polars",None)
    fallback = common_panel(histories,through=through)
    assert fallback[0:2]==native[0:2] and fallback[3]=="NUMPY_FALLBACK"
    np.testing.assert_array_equal(native[2],fallback[2])


def test_frozen_portfolio_weights_and_reference_share_the_same_holdout():
    pytest.importorskip("pypfopt")
    pytest.importorskip("riskfolio")
    rng = np.random.default_rng(42)
    train = rng.normal(.0003,[.01,.018,.02,.025],(216,4))
    future = rng.normal(.0003,[.01,.018,.02,.025],(63,4))
    prices = np.vstack([np.ones(4),np.cumprod(1+future,axis=0)])*100
    original = compare_allocations(list("ABCD"),train,prices)
    changed = compare_allocations(list("ABCD"),train,prices**1.5)
    for engine in original:
        assert original[engine]["status"]=="RESEARCH_ONLY"
        assert original[engine]["weights"]==changed[engine]["weights"]
        assert sum(original[engine]["weights"].values())==pytest.approx(1)
        assert original[engine]["holdout"]!=changed[engine]["holdout"]
    assert len(original["PYPFOPT"]["frontier"])==4
    assert set(original["RISKFOLIO"]["variance_contributions"])==set("ABCD")
    assert list(original["RISKFOLIO"]["variance_contributions"].values())==pytest.approx([.25]*4,abs=.01)


def test_talib_and_econometric_benchmarks_report_metrics_on_completed_history():
    pytest.importorskip("talib")
    pytest.importorskip("statsmodels")
    pytest.importorskip("arch")
    rng = np.random.default_rng(42)
    x = rng.normal(.0003,[.01,.018,.02,.025],(279,4))
    prices = np.vstack([np.ones(4),np.cumprod(1+x,axis=0)])*100
    ta = technical_indicators(list("ABCD"),prices,"2024-01-02")
    assert ta["as_of_session"]=="2024-01-02" and 0<=ta["assets"]["A"]["rsi14"]<=100
    basket = x.mean(axis=1)
    fitted = time_series_models(basket[:216],basket[216:])
    assert fitted["ARIMA"]["baseline_test_mse"]==pytest.approx(np.mean(basket[216:]**2))
    assert fitted["ARIMA"]["test_mse"]>=0
    assert np.isfinite(fitted["GARCH"]["test_qlike"])


def test_replay_exports_the_same_previous_session_signal_the_engine_consumes(services):
    from finding_alphas.research.integrations import run_integrations

    client,service = services
    stamp = now()
    base = stamp.date()-timedelta(days=100)
    history = {base+timedelta(days=i):100+i for i in range(100)}
    before = close_replay({"ACWI":history},through=stamp.date())
    changed = dict(history)
    date_of_order = date.fromisoformat(before["rows"][2]["session"])
    changed[date_of_order] = 1.
    after = close_replay({"ACWI":changed},through=stamp.date())
    assert before["rows"][2]["target_units"]==after["rows"][2]["target_units"]
    assert before["rows"][2]["signal_session"]<str(date_of_order)
    service.db.execute("INSERT INTO evaluation_capture VALUES('closes','ACWI',%s,%s)",
        (stamp,Jsonb(dict(base_currency="EUR",prices={str(d):p for d,p in history.items()}))))
    report=run_integrations(service.db,as_of=stamp)
    replay=report["execution"]
    exported=client.get(f"/api/portfolio/quant-integrations/replay/{replay['replay_id']}.csv")
    assert exported.status_code==200
    assert exported.text.splitlines()[0]=="session,close_eur,signal_session,target_units"
    assert str(date_of_order) in exported.text
    assert not service.db.all("SELECT * FROM paper_event")


@pytest.mark.skipif(not NAUTILUS_PYTHON.is_file(),reason="Optional isolated Nautilus runtime")
def test_nautilus_executes_a_later_observed_close_and_charges_commission():
    base = date(2024,1,1)
    rows = [dict(session=str(base+timedelta(days=i+1)),signal_session=str(base+timedelta(days=i)),
                 close_eur=100.+5*i,target_units=int(i in (1,2,4))) for i in range(6)]
    result = run_engine("nautilus",dict(rows=rows,starting_cash_eur=1000,fee_bps=10))
    assert result["status"]=="NAUTILUS_REPLAY_COMPLETE" and not result["operational"]
    assert [fill["session"] for fill in result["fills"]]==[rows[i]["session"] for i in (1,3,4,5)]
    assert result["fees_eur"]==pytest.approx(.48) and result["final_value_eur"]==pytest.approx(1014.52)
