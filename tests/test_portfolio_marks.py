from datetime import datetime,timezone
from types import SimpleNamespace
import pytest
from data.portfolio_marks import mark_portfolio

def test_nav_cash_cost_fx_and_tax_reserve_are_not_double_counted():
    state=dict(cash_eur=1000,tax_reserve_eur=50,lots=[dict(ticker='TEST',remaining=10,cost=8000,region='USA',style='VALUE')],regions={'USA':.3})
    now=datetime.now(timezone.utc)
    result=mark_portfolio(state,loader=lambda _:SimpleNamespace(data=dict(price=12,currency='USD',quote_metadata={'quote_time':now.isoformat()})),fx_loader=lambda _:dict(currency_per_eur=1.2,date=now.date().isoformat(),source='fixture'))
    assert result['nav_eur']==1100 and result['nav_after_reserve_eur']==1050
    assert result['unrealized_pnl_eur']==20
    assert result['region_weights']['USA']==pytest.approx(100/1100)

def test_missing_fx_blocks_nav_instead_of_marking_position_zero():
    state=dict(cash_eur=1000,tax_reserve_eur=0,lots=[dict(ticker='TEST',remaining=10,cost=8000,region='USA',style='VALUE')],regions={'USA':.3})
    now=datetime.now(timezone.utc)
    result=mark_portfolio(state,loader=lambda _:SimpleNamespace(data=dict(price=12,currency='USD',quote_metadata={'quote_time':now.isoformat()})),fx_loader=lambda _:dict(currency_per_eur=0,date=now.date().isoformat(),source='fixture'))
    assert not result['complete'] and result['nav_eur'] is None
    assert result['positions'][0]['market_value_cents'] is None
