from copy import deepcopy
from datetime import datetime,timezone
import pytest
from financial_core.provisional_policy import assess,POLICY
from financial_core.paper_manager import PaperManager

def fixture(monkeypatch):
    candidate=dict(ticker='TEST',quantitative_eligible=True,filter_failures=[],selection_filters={'max_price_earnings':10})
    result=dict(id='snapshot',ticker='TEST',status='COMPLETE',generated_at=datetime.now(timezone.utc).isoformat(),
        investment_gate=dict(status='BLOCKED',reasons=['CRITICAL_EVIDENCE_PENDING']),
        final={'upside':.2},checkpoints=[],nodes=[],research_validation=dict(status='PROVISIONAL',pending=['Sector evidence missing']))
    monkeypatch.setattr('financial_core.company_screening.evaluate_analysis',lambda *a:dict(quantitative_eligible=True,filter_failures=[],research_style='VALUE'))
    return candidate,result

def test_permission_does_not_promote_thesis_or_manufacture_qualitative_passes(monkeypatch):
    candidate,result=fixture(monkeypatch);before=deepcopy(result)
    verified,checks=assess(candidate,result)
    assert verified['quantitative_eligible'] and checks['qualitative']['status']=='PENDING'
    assert 'Sector evidence missing' in checks['qualitative']['gaps']
    assert result==before and 'macro' not in checks
    result['checkpoints']=[dict(status='FAIL')]
    with pytest.raises(ValueError,match='Mathematical'):assess(candidate,result)

def test_unknown_numerical_gate_is_not_permission_to_trade(monkeypatch):
    candidate,result=fixture(monkeypatch)
    result['investment_gate']['reasons']=['ACCOUNTING_BALANCE_MISMATCH']
    with pytest.raises(ValueError,match='Hard investment'):assess(candidate,result)
    result['generated_at']='2000-01-01T00:00:00+00:00'
    with pytest.raises(ValueError,match='24h'):assess(candidate,result)

def test_atomic_provisional_limits_idempotency_and_risk_journal(monkeypatch,tmp_path):
    candidate,result=fixture(monkeypatch);_,checks=assess(candidate,result)
    manager=PaperManager(tmp_path/'ledger.sqlite')
    def order(i,quantity=5):return dict(request_id=str(i),side='BUY',ticker='T'+str(i),quantity=quantity,price_eur=100,
        region='EUROPE',style='VALUE',analysis_id='s'+str(i),thesis='Provisional test',checks=checks,execution_policy=POLICY)
    first=manager.trade(**order(0));assert manager.trade(**order(0))['cash_eur']==first['cash_eur']==24500
    assert first['events'][0]['payload']['checks']['qualitative']['status']=='PENDING'
    assert first['events'][0]['payload']['execution_policy']==POLICY
    with pytest.raises(ValueError,match='Provisional'):manager.trade(**order(1,6))
    for i in range(1,10):manager.trade(**order(i))
    with pytest.raises(ValueError,match='Provisional aggregate'):manager.trade(**order(10))
    assert manager.state()['cash_eur']==20000 and len(manager.state()['events'])==10
