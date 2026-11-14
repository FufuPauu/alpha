from api import paper_watch
from api import desktop

def test_watch_records_missing_sector_evidence_without_making_trades(monkeypatch):
    monkeypatch.setattr(desktop,'new_analysis',lambda request:{'id':'snapshot'})
    monkeypatch.setattr(desktop,'job',lambda identifier:{'status':'complete'})
    monkeypatch.setattr(desktop,'analysis',lambda identifier:dict(status='COMPLETE',final={'upside':.8},sector_policy={'missing':['Clinical evidence']}))
    paper_watch.STOP.clear()
    rows=paper_watch.cycle(['EXAMPLE'])
    assert rows[0]['action']=='REVIEW' and rows[0]['sector_missing']==['Clinical evidence']
    assert rows[0]['upside']==.8

def test_watch_source_failure_is_blocked_not_a_synthetic_price(monkeypatch):
    def fail(request):raise ValueError('Provider unavailable')
    monkeypatch.setattr(desktop,'new_analysis',fail)
    paper_watch.STOP.clear()
    rows=paper_watch.cycle(['EXAMPLE'])
    assert rows[0]['action']=='BLOCKED' and 'Provider unavailable' in rows[0]['reason']
    assert 'price' not in rows[0]
