import pytest
from api import paper_autonomy as a

@pytest.fixture(autouse=True)
def isolated_authority(monkeypatch,tmp_path):
    monkeypatch.setattr(a,'CLOUD_AUTHORITY',tmp_path/'authority.json')


def test_provisional_thesis_never_creates_paper_fill(monkeypatch):
    monkeypatch.setattr(a,'STATE',{'allow_provisional':False})
    monkeypatch.setattr('api.desktop.analysis',lambda _:dict(investment_gate={'status':'PROVISIONAL'}))
    with pytest.raises(ValueError,match='not validated'):a.execute(dict(ticker='ABC',analysis_id='id'))

def test_validated_thesis_does_not_invent_six_execution_sources(monkeypatch):
    monkeypatch.setattr(a,'STATE',{'allow_provisional':False})
    monkeypatch.setattr('api.desktop.analysis',lambda _:dict(investment_gate={'status':'VALIDATED'},final={'upside':.2},data={}))
    with pytest.raises(ValueError,match='six sourced'):a.execute(dict(ticker='ABC',analysis_id='id',quantitative_eligible=True))

def test_cycle_submits_once_then_records_blocks_and_persists_next_run(monkeypatch,tmp_path):
    from threading import Event
    monkeypatch.setattr(a,'STOP',Event())
    from api import discovery_jobs
    monkeypatch.setattr(a,'PATH',tmp_path/'autonomy.json')
    monkeypatch.setattr(a,'STATE',dict(enabled=True,cycles=[],interval_seconds=21600))
    monkeypatch.setattr(discovery_jobs,'submit',lambda *args,**kw:dict(id='job'))
    monkeypatch.setattr(discovery_jobs,'status',lambda _:dict(status='complete',result={'ranked_analyses':[{'ticker':'ABC'}]}))
    def fail(_):raise ValueError('Unverified evidence')
    monkeypatch.setattr(a,'execute',fail)
    a.step();assert a.STATE['current_job']=='job'
    a.step();assert a.STATE['cycles'][0]['decisions'][0]['action']=='BLOCKED'
    assert 'current_job' not in a.STATE and a.STATE['next_cycle_at']>0
    assert a.PATH.exists()

def test_visited_company_does_not_always_consume_research_budget():
    from financial_core.company_screening import research_queue
    rows=[dict(ticker='OLD',region='EUROPE',currency='EUR',preliminary_score=99,research_visits=5,capitalization_group='LARGE'),
          dict(ticker='NEW',region='EUROPE',currency='EUR',preliminary_score=80,research_visits=0,capitalization_group='LARGE')]
    assert research_queue(rows,1)['items'][0]['ticker']=='NEW'

def test_ready_candidate_produces_bounded_idempotent_ticket(monkeypatch):
    from types import SimpleNamespace
    from datetime import date
    checks={k:dict(status='PASS',source='https://example.com/test-fixture',date=date.today().isoformat()) for k in ('macro','micro','company','sector','theme','news')}
    monkeypatch.setattr('api.desktop.analysis',lambda _:dict(investment_gate={'status':'VALIDATED'},final={'upside':.2},data={'paper_execution_checks':checks}))
    monkeypatch.setattr('financial_core.paper_manager.PaperManager',lambda:SimpleNamespace(state=lambda:dict(lots=[],available_eur=1500)))
    monkeypatch.setattr('data.portfolio_marks.mark_portfolio',lambda _:dict(positions=[dict(status='OBSERVED',market_value_cents=12345)]))
    orders=[];monkeypatch.setattr('api.paper_manager.ticket',lambda order:orders.append(order))
    candidate=dict(ticker='ABC',analysis_id='snapshot',quantitative_eligible=True,region='EUROPE',research_style='VALUE')
    assert a.execute(candidate)['action']=='BUY'
    a.execute(candidate)
    assert orders[0].quantity==8 and orders[0].quantity*orders[0].price_eur<=1000
    assert orders[0].request_id==orders[1].request_id


def test_local_worker_cannot_trade_when_cloud_owns_ledger(monkeypatch):
    a.CLOUD_AUTHORITY.write_text('{}')
    monkeypatch.delenv('FINDING_ALPHAS_CLOUD',raising=False)
    with pytest.raises(ValueError,match='sole paper ledger writer'):a.execute({})
