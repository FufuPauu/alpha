from datetime import datetime,timezone
import pytest
from financial_core.paper_manager import PaperManager,savings_tax_cents
from financial_core.sector_policy import sector_policy

def checks():return {key:dict(status='PASS',source='https://example.org/research',date=datetime.now(timezone.utc).isoformat()) for key in ('macro','micro','company','sector','theme','news')}
def order(**changes):
    result=dict(request_id='one',side='BUY',ticker='EXAMPLE',quantity=10,price_eur=100,fees_eur=2,region='EUROPE',style='VALUE',analysis_id='snapshot',thesis='Test financial thesis',checks=checks())
    result.update(changes);return result

def test_fifo_fees_tax_and_idempotency(tmp_path):
    m=PaperManager(tmp_path/'m.sqlite');buy=order()
    m.trade(**buy);assert m.trade(**buy)['cash_eur']==23998
    with pytest.raises(ValueError):m.trade(**dict(buy,quantity=11))
    sold=m.trade(**order(request_id='sell',side='SELL',quantity=5,price_eur=150))
    assert sold['realized_pnl_eur']==247
    assert sold['tax_reserve_eur']==46.93
    assert sold['available_eur']==sold['cash_eur']-46.93
    assert sold['lots'][0]['remaining']==5 and sold['lots'][0]['cost']==50100
    assert PaperManager(tmp_path/'m.sqlite').state()['cash_eur']==sold['cash_eur']

@pytest.mark.parametrize('base,tax',[(0,0),(600000,114000),(5000000,1038000),(20000000,4488000),(30000000,7188000),(40000000,10188000)])
def test_progressive_scale_is_marginal(base,tax):assert savings_tax_cents(base)==tax

def test_invalid_decisions_and_position_caps_fail_without_modifying_cash(tmp_path):
    m=PaperManager(tmp_path/'m.sqlite')
    for change in [dict(quantity=30),dict(side='SELL'),dict(checks={}),dict(price_eur=float('nan')),dict(region='UNKNOWN')]:
        with pytest.raises((ValueError,ArithmeticError)):m.trade(**order(**change))
        assert m.state()['cash_eur']==25000

def test_losses_do_not_silently_release_tax_reserve(tmp_path):
    m=PaperManager(tmp_path/'m.sqlite');m.trade(**order())
    m.trade(**order(request_id='profit',side='SELL',quantity=5,price_eur=150))
    loss=m.trade(**order(request_id='loss',side='SELL',quantity=5,price_eur=50))
    assert loss['realized_pnl_eur']==-6 and loss['tax_reserve_eur']==46.93

def test_pharma_and_mines_do_not_claim_generic_dcf_is_complete():
    for industry,key in [('Biotechnology','pharma'),('Drug Manufacturers - General','pharma'),('Gold Mining','mining'),('Aerospace & Defense','defense')]:
        p=sector_policy(dict(status='COMPLETE',data={'company_profile':{'industry':industry}}))
        assert p['family']==key and not p['automated_purchase_allowed'] and p['missing']

def test_subcent_unit_prices_round_only_once_and_classification_cannot_evade_caps(tmp_path):
    m=PaperManager(tmp_path/'m.sqlite')
    m.trade(**order(price_eur=1.005,quantity=2,fees_eur=0))
    assert m.state()['cash_eur']==24997.99
    assert m.state()['lots'][0]['cost']==201
    with pytest.raises(ValueError,match='reclasificar'):m.trade(**order(request_id='changed',region='USA'))
