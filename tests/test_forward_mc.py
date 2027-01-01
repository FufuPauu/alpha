from decimal import Decimal

import numpy as np
import pytest

from finding_alphas.portfolio.capital import trade_amount
from finding_alphas.portfolio.ledger import tax_scenario
from finding_alphas.portfolio.forward_mc import (
    liquidation_proceeds,tax_reserve_eur,market_paths,evaluate_alternatives)


def test_vectorized_liquidation_and_tax_match_the_existing_ledger():
    values=[10.,550.,6000.,12345.67,50000.,200000.,300000.,450000.]
    for value in values:
        _,gross,fee=trade_amount(Decimal(str(value)),1,is_buy=False)
        assert liquidation_proceeds(value)==pytest.approx((gross-fee)/100)
        assert tax_reserve_eur(value)==pytest.approx(tax_scenario({2032:round(value*100)})/100)


def test_more_than_ten_thousand_paths_are_reproducible_and_preserve_a_cash_account():
    paths=market_paths(np.zeros((1,1)),draws=10001,annual_drift=0.,
        drift_uncertainty=0.,asset_drift_uncertainty=0.,protected_assets=(0,))
    repeat=market_paths(np.zeros((1,1)),draws=10001,annual_drift=0.,
        drift_uncertainty=0.,asset_drift_uncertainty=0.,protected_assets=(0,))
    assert np.array_equal(paths,repeat) and paths.shape==(10001,73,1)
    results=evaluate_alternatives(paths,alternatives=[dict(id="HOLD_CURRENT",
        units=[0],cost_basis_eur=[0],cash_eur=25000.)],prices=[100],
        initial_net_nav=25000.,benchmark_index=0)
    assert results[0]["mean_terminal_eur"]==25000.
    assert results[0]["loss_frequency"]==0.
    assert results[0]["mean_monthly_max_drawdown"]==0.
    with pytest.raises(ValueError):
        market_paths(np.eye(1),draws=10000)


def test_current_decision_profit_is_compared_against_current_nav():
    paths=np.ones((10001,73,1))
    paths[:,1:]=2.
    alternatives=[dict(id="HOLD_CURRENT",units=[10],cost_basis_eur=[500.],cash_eur=9000.)]
    result=evaluate_alternatives(paths,alternatives=alternatives,prices=[100.],
        initial_net_nav=10000.,benchmark_index=0)[0]
    sale=float(liquidation_proceeds(2000.))
    expected=9000.+sale-float(tax_reserve_eur(sale-500.))
    assert result["mean_terminal_eur"]==pytest.approx(expected)
    assert result["mean_total_return"]==pytest.approx(expected/10000.-1)
