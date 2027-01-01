"""Independent economic identities and discovery fairness regressions."""
from copy import deepcopy
from uuid import uuid4

import numpy as np
import pytest

from test_rebuild_integration import services,sample
from test_rebuild_models import years
from test_quant_batch import business
from finding_alphas.db import Jsonb,now,upsert_instruments
from finding_alphas.portfolio.diagnostics import risk_diagnostics
from finding_alphas.research.quant import valuation_diagnostics
from finding_alphas.research.selection import discovery_batch,research_priority
from finding_alphas.research.valuation import ModelInputs,value_equity
from finding_alphas.research.risk import empirical_tail


def test_tail_attribution_adds_up_and_identifies_a_hedge_in_the_same_bad_days():
    x=np.tile([[-.1,.03],[.01,-.005],[.0,.0]],(30,1))
    w=[.5,.2]
    d=risk_diagnostics(x,['RISK','HEDGE'],w)
    assert d['es95_daily']==pytest.approx(empirical_tail(-(x@w),.95)[1])
    assert sum(r['es_contribution'] for r in d['contributions'])==pytest.approx(d['es95_daily'])
    assert d['contributions'][1]['es_contribution']<0
    assert d['effective_positions']==pytest.approx(.7**2/(.5**2+.2**2))


def test_fractional_tail_ties_do_not_depend_on_column_order():
    rng=np.random.default_rng(7)
    x=rng.normal(0,.01,(81,3));w=np.array([.08,.06,.1])
    d=risk_diagnostics(x,['A','B','C'],w)
    reverse=risk_diagnostics(x[:,::-1],['C','B','A'],w[::-1])
    assert sum(r['es_contribution'] for r in d['contributions'])==pytest.approx(d['es95_daily'])
    assert {r['symbol']:r['es_contribution'] for r in d['contributions']}==pytest.approx(
        {r['symbol']:r['es_contribution'] for r in reverse['contributions']})
    assert d['sampling_interval']['low']<=d['sampling_interval']['high']
    assert d==risk_diagnostics(x,['A','B','C'],w)


def test_no_history_or_flat_cash_cannot_manufacture_risk_or_diversification():
    assert risk_diagnostics(np.zeros((79,2)),['A','B'],[.2,.3])['status']=='INSUFFICIENT_COMMON_HISTORY'
    d=risk_diagnostics(np.zeros((100,2)),['A','B'],[0,0])
    assert d['es95_daily']==d['effective_positions']==0
    assert d['sampling_interval']['low']==d['sampling_interval']['high']==0


def fcff_snapshot():
    s=sample(uuid4()) | dict(status='COMPLETE',reporting_currency='EUR',annual=years())
    s['valuation']=value_equity(s['annual'],40,40,ModelInputs())
    return s


def test_reverse_valuation_reproduces_the_operating_model_and_recovers_known_growth():
    s=fcff_snapshot();before=deepcopy(s)
    # Set the observed price to the independently computed model value.
    s['valuation']['assumptions']['comparison_price']=s['valuation']['price']
    d=valuation_diagnostics(s)
    assert d['reproduced_base_price']==pytest.approx(before['valuation']['price'])
    assert any(g==pytest.approx(s['valuation']['assumptions']['growth'],abs=1e-8) for g in d['implied_growth_roots'])
    assert all(abs(residual)<1e-7 for residual in d['root_price_residuals'])
    assert d['discount_sensitivity'][0]['price']>d['discount_sensitivity'][1]['price']>d['discount_sensitivity'][2]['price']
    assert s['valuation']['price']==before['valuation']['price']


def test_reverse_valuation_discloses_no_solution_and_never_applies_fcff_to_banks():
    s=fcff_snapshot();s['valuation']['assumptions']['comparison_price']=1e9
    assert valuation_diagnostics(s)['inverse_status']=='NO_BRACKETED_ROOT'
    s['valuation']['method']='RESIDUAL_INCOME'
    assert valuation_diagnostics(s)['status']=='NOT_APPLICABLE'


def row(symbol,cik,*,new=False,held=False):
    s=business(symbol,cik);s['metrics']['daily_turnover_eur']=1e6
    return dict(symbol=symbol,name=symbol,cik=cik,isin=None,country='US',sector='Technology',
                snapshot=None if new else s,research_tier=1 if new else 0,held=held,stage=cik)


def test_discovery_reserves_capacity_for_unseen_companies_and_protects_holdings():
    rows=[row('REFRESH'+str(i),100+i) for i in range(12)]
    rows += [row('NEW'+str(i),200+i,new=True) for i in range(6)]+[row('HELD',999,held=True)]
    selected=discovery_batch(rows,7)
    assert selected[0]['symbol']=='HELD'
    assert sum(r['selection_lane']=='DISCOVERY' for r in selected)==2
    assert sum(r['selection_lane']=='REFRESH' for r in selected)==4
    assert len({r['issuer_group'] for r in selected})==7


def test_discovery_blocks_other_listings_of_active_issuers_and_handles_small_refills():
    rows=[row('A',1),row('B',2,new=True)]
    assert [r['symbol'] for r in discovery_batch(rows,2,pending=[business('ACTIVE',1)])]==['B']
    assert discovery_batch(rows,1,discovery_slots=0)[0]['symbol']=='A'
    assert discovery_batch(rows,1,discovery_slots=1)[0]['symbol']=='B'
    rows[0]['snapshot']['cik']=None
    assert [r['symbol'] for r in discovery_batch(rows,2,pending=[business('ACTIVE',1)])]==['B']


def test_research_priority_caps_extreme_valuation_and_penalises_uncertainty_and_conflicts():
    s=business('A',1)
    s['valuation']['upside']=.7
    s['valuation']['uncertainty']['relative_interval_width']=.2
    first=research_priority(s)['score']
    s['valuation']['upside']=100
    assert research_priority(s)['score']==first
    s['valuation']['uncertainty']['relative_interval_width']=2
    assert research_priority(s)['score']<first
    s['controls']['conflicting_fields']=['revenue']
    assert research_priority(s)['score']<first*.5


def test_scheduler_really_queues_both_lanes_and_blocks_a_pending_issuer_alias(services):
    _,service=services
    stamp=now()
    with service.db.transaction() as conn:
        upsert_instruments(conn,[dict(symbol=s,name=s,country='US',currency='USD',cik=cik,
            provider_cap=1e9,source_url='fixture',observed_at=stamp) for s,cik in [('A',1),('ALIAS',1),('NEW',2),('OLD',3)]])
    service.queue.enqueue('research',{'symbol':'ALIAS','automatic':True},'active')
    s=sample(uuid4()) | dict(symbol='OLD',cik=3,status='COMPLETE',version='research-2.0',reporting_currency='USD')
    service.db.execute("INSERT INTO analysis VALUES(%s,'OLD',%s,%s,'fixture',now())",(s['id'],stamp,Jsonb(s)))
    result=service.scheduler.dispatch('balanced')
    queued=service.db.all("SELECT payload,priority FROM job WHERE key LIKE 'balanced:%'")
    assert result['queued']==2 and {r['payload']['symbol'] for r in queued}=={'OLD','NEW'}
    assert {r['payload']['selection_lane'] for r in queued}=={'DISCOVERY','REFRESH'}
    assert {r['priority'] for r in queued}=={6}  # FIFO prevents an exploration queue from permanent starvation.
    active=service.db.one("SELECT priority,payload FROM job WHERE key='active'")
    assert active['priority']==6 and active['payload']['symbol']=='ALIAS'


def test_pipeline_counts_all_active_jobs_even_older_than_the_daily_summary(services):
    client,service=services
    service.db.execute('INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)')
    service.queue.enqueue('research',{'symbol':'OLD'},'old')
    service.db.execute("UPDATE job SET created_at=now()-interval '2 days'")
    view=client.get('/api/portfolio/manager').json()['research_pipeline']
    assert view['active']==[{'state':'QUEUED','count':1}]
    assert view['totals']==[]
