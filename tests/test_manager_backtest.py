from copy import deepcopy

import pytest

from finding_alphas.portfolio.replay import replay_manager
from finding_alphas.research.manager_backtest import capital_summary,compare_trade_discipline,run_manager_backtest
from test_autonomous_quant import replay_fixture, replay_forecast
from datetime import date


def test_backtest_capital_reconciles_with_unrealized_costs_and_paid_dividends():
    days,snapshot,market=replay_fixture()
    market["ABC"]["actions"]=[dict(id="dividend",kind="DIVIDEND",effective_at=str(days[112]),
        amount_eur=1,payment_at=str(days[115]))]
    before=deepcopy((snapshot,market))
    replay=replay_manager([snapshot],market,forecast_provider=replay_forecast,rebalance_every=1)
    summary=capital_summary(replay)
    assert summary["purchases"]>0 and summary["accounting_complete"]
    assert summary["dividends_paid_eur"]>0
    reconciled=(summary["realized_capital_gain_eur"]+summary["unrealized_capital_gain_eur"]
                +summary["dividends_paid_eur"]+summary["final_receivables_eur"]-summary["final_tax_reserve_eur"])
    assert summary["total_net_gain_eur"]==pytest.approx(reconciled)
    assert (snapshot,market)==before


def test_delisted_capital_loss_remains_in_backtest_accounting():
    days,snapshot,market=replay_fixture()
    market["ABC"]["actions"]=[dict(id="bankruptcy",kind="DELISTING",effective_at=str(days[130]),cash_per_share_eur=0)]
    summary=capital_summary(replay_manager([snapshot],market,forecast_provider=replay_forecast,rebalance_every=1))
    assert summary["delisting_settlements"]==1
    assert summary["realized_capital_gain_eur"]<0
    assert summary["total_net_gain_eur"]==summary["realized_capital_gain_eur"]


def test_missing_historical_universe_cannot_be_reported_as_zero_trades():
    result=run_manager_backtest({},filters={},end=date(2026,11,27))
    assert result["performance"] is None
    assert result["protocol"]["start"]=="2010-01-01"
    assert not result["protocol"]["benchmark_required"]


def test_discipline_comparison_checks_next_close_with_actual_costs():
    days,snapshot,market=replay_fixture()
    snapshot["selection_evidence"]["checks"]=[dict(code="MIN_MARGIN_OF_SAFETY",required=.32)]
    market["ABC"]["execution_prices"][str(days[101])]=102.
    result=compare_trade_discipline([snapshot],market,forecast_provider=replay_forecast,rebalance_every=1,universe_verified=True,end=days[101])
    assert result["baseline"]["buys"]==1
    assert result["revised"]["buys"]==0 and result["revised"]["blocked"]["ENTRY_PRICE_ABOVE_CEILING"]==1
