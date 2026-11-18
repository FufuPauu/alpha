from copy import deepcopy
from datetime import date
import numpy as np
import pytest
from data.statement_enrichment import extend_history
from data.free_sources import normalize_companyfacts
from financial_core.company_facts import build_company_facts

def annual(year,revenue=100,assets=200):
    period=f'{year}-12-31'
    return dict(period=period,currency='USD',source='Reported fixture',values={
        k:dict(value=v,source='Reported fixture',period=period,currency='USD',unit='currency')
        for k,v in dict(revenue=revenue,assets=assets,liabilities=120,equity=60,total_equity=80,common_equity=60,ebit=30,net_income=20,operating_cashflow=25,capex=5).items()})

def test_balance_uses_consolidated_equity_without_replacing_common_equity():
    row=annual(2025);result=dict(currency='USD',data=dict(statements=[row],fundamentals={'market_cap':600}))
    facts=build_company_facts(result)
    assert facts['balance_check']['status']=='PASS'
    assert facts['metrics']['price_book']['value']==10 # common equity, not consolidated 80
    row['values']['total_equity']['value']=81
    assert build_company_facts(result)['balance_check']['status']=='FAIL'

def test_history_requires_independent_anchors_and_preserves_current_reports():
    data=dict(statements=[annual(2025),annual(2024,90)])
    before=deepcopy(data['statements'])
    official=dict(source='https://data.sec.gov/example',statements=[annual(y,90 if y==2024 else 100) for y in range(2024,2014,-1)])
    audit=extend_history(data,official)
    assert audit['status']=='EXTENDED' and len(data['statements'])==11
    assert data['statements'][:2]==before
    bad=deepcopy(official)
    for row in bad['statements']:row['values']['assets']['value']=999;row['values']['revenue']['value']=999
    original=dict(statements=before)
    assert extend_history(original,bad)['status']=='CONFLICTING_VINTAGES' and original['statements']==before

def test_history_never_bridges_missing_years_or_currency_changes():
    data=dict(statements=[annual(2025),annual(2024,90)])
    older=annual(2022);other=annual(2023);other['currency']='EUR'
    assert extend_history(data,dict(source='official',statements=[annual(2024,90),older,other]))['added_periods']==[]

def test_sec_normalizer_rejects_nonfinite_and_future_revisions_and_preserves_lineage():
    def fact(value,filed='2026-02-01'):
        return dict(start='2025-01-01',end='2025-12-31',filed=filed,form='10-K',val=value)
    raw=dict(facts={'us-gaap':{'Revenues':{'units':{'USD':[fact(100),fact(float('nan')),fact(500,'2099-01-01')]}}}})
    rows=normalize_companyfacts(raw,'2026-03-01')
    cell=rows[0]['values']['revenue']
    assert cell['value']==100 and cell['source']=='SEC XBRL' and cell['unit']=='currency' and cell['period']=='2025-12-31'

def test_research_groups_diversify_without_deleting_or_merging_listings():
    from data.research_identity import apply_visits,record_visit,group_key
    from financial_core.company_screening import research_queue
    rows=[dict(ticker=t,name=name,region='EUROPE',currency='EUR',capitalization_group='LARGE',preliminary_score=score)
          for t,name,score in [('A.DE','Example Corporation',100),('A.VI','Example Corporation',99),('B.PA','Other Corporation',80)]]
    original=deepcopy(rows);visits={};record_visit(visits,rows[0]);apply_visits(rows,visits)
    assert rows[1]['research_visits']==1
    chosen=research_queue(rows,3)['items']
    assert {group_key(r) for r in chosen}=={group_key(rows[0]),group_key(rows[2])}
    assert [r['ticker'] for r in rows]==[r['ticker'] for r in original]

def test_debt_derivation_requires_all_observed_components_from_same_filing():
    def record(value,instant=True,filed='2026-02-01'):
        return dict(val=value,end='2025-12-31',filed=filed,form='10-K',accn='filing',**({} if instant else {'start':'2025-01-01'}))
    tags={'Revenues':record(100,False),'LongTermDebtCurrent':record(3),'LongTermDebtNoncurrent':record(20),'ShortTermBorrowings':record(0)}
    def raw(tags):return {'facts':{'us-gaap':{tag:{'units':{'USD':[r]}} for tag,r in tags.items()}}}
    values=normalize_companyfacts(raw(tags),'2026-03-01')[0]['values']
    assert values['debt']['value']==23
    missing=dict(tags);missing.pop('ShortTermBorrowings')
    assert 'debt' not in normalize_companyfacts(raw(missing),'2026-03-01')[0]['values']
    mismatch=deepcopy(tags);mismatch['ShortTermBorrowings']['filed']='2026-02-02'
    assert 'debt' not in normalize_companyfacts(raw(mismatch),'2026-03-01')[0]['values']

def test_sec_access_block_is_shared_across_clients_without_repeating_requests(monkeypatch,tmp_path):
    import requests
    from data.free_sources import PublicDataClient,PublicSourceCooldown
    calls=[]
    class Response:
        status_code=429;headers={'Retry-After':'1200'}
        def raise_for_status(self):raise requests.HTTPError('rate limited',response=self)
    def get(*a,**k):calls.append(a[0]);return Response()
    monkeypatch.setattr('data.free_sources.requests.get',get)
    with pytest.raises(requests.HTTPError):PublicDataClient(tmp_path).get_json('https://www.sec.gov/files/company_tickers.json')
    with pytest.raises(PublicSourceCooldown):PublicDataClient(tmp_path).get_json('https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json')
    assert len(calls)==1
