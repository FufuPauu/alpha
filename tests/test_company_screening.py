from copy import deepcopy
import time
from threading import Lock
import pytest
from financial_core.company_screening import prescreen, research_queue, evaluate_analysis, select_shortlist, ScreeningFilters


def issuer(ticker='ABC', **changes):
    return dict(ticker=ticker, region='EUROPE', currency='EUR', sector='Technology',
                capitalization_group='LARGE', market_cap_eur=20e9,
                provider_ratios=dict(roe=.20,operatingMargin=.25,netMargin=.15,revenueGrowth=.10,pe=20,evEbitda=12),
                preliminary_score=80, **changes)


def full_analysis():
    return dict(id='a'*32,status='COMPLETE',price=70,currency='EUR',
        valuation_explanation={'model_base_price':100},
        business_quality=dict(summary=dict(coverage=.25,known=15,applicable=60),decision='RESEARCH_ONLY',
            criteria=[dict(id=f'Q{i:02}',status='PASS',sources=['https://issuer.example/annual'],periods=['2025-12-31']) for i in list(range(1,29))+[30,29]]),
        data={'forecast_reconciliation':{'status':'PASS'}},
        layers={'2':{'metrics':{'base_price':100}},'4':{'metrics':dict(
            percentiles={'p10':65,'p50':101,'p90':130},fragility=.20,rejected_fraction=.01,
            computed_draws=20000,numerical_checkpoints=[dict(converged=True)],
            price_samples=[1]*5000)}},
        quant={'status':'OK','metrics':{'annualized_volatility':.25,'max_drawdown':-.30}},
        nodes=[],checkpoints=[],downloads={'pdf':'/pdf','excel':'/excel'})


def test_ranking_is_cap_invariant_and_missing_data_never_receives_full_credit():
    small=issuer('SMALL');big=issuer('BIG');big['market_cap_eur']=3000e9
    sparse=issuer('SPARSE');sparse['provider_ratios']={'roe':.20}
    missing=issuer('MISSING');missing['provider_ratios']={}
    rows={r['ticker']:r for r in prescreen([small,big,sparse,missing])['items']}
    assert rows['SMALL']['preliminary_score']==rows['BIG']['preliminary_score']
    assert rows['SPARSE']['preliminary_score']<rows['SMALL']['preliminary_score']
    assert rows['MISSING']['preliminary_score']==0 and not rows['MISSING']['prescreen_eligible']
    assert rows['SMALL']['preliminary_components']['roe']['percentile']==.5


def test_sector_peers_prevent_industrial_margins_from_dominating_banks():
    banks=[issuer('B'+str(i)) for i in range(5)]
    for b in banks:b['sector']='Finance';b['provider_ratios']={'roe':.12,'netMargin':.20,'revenueGrowth':.05,'pe':10,'pb':1}
    industrial=[issuer('T'+str(i)) for i in range(5)]
    for t in industrial:t['provider_ratios']['netMargin']=.90
    r=prescreen(banks+industrial)['items'];bank=next(x for x in r if x['ticker']=='B0')
    assert bank['peer_scope']=='SECTOR' and bank['peer_count']==5
    assert 'operatingMargin' not in bank['preliminary_components'] and 'ev_yield' not in bank['preliminary_components']
    assert bank['preliminary_components']['netMargin']['percentile']==.5


def test_explicit_filters_fail_when_the_required_observation_is_missing():
    row=issuer();row['provider_ratios'].pop('roe')
    result=prescreen([row],{'min_roe':.1})['items'][0]
    assert 'MIN_ROE' in result['filter_failures']
    with pytest.raises(ValueError):ScreeningFilters(min_cap_eur=100,max_cap_eur=50)


def test_research_queue_does_not_waste_attempts_on_missing_currency_inputs():
    bad=issuer('NO_RF');bad['currency']='CHF'
    good=issuer('EUR');good['preliminary_score']=70
    result=research_queue([bad,good],10)
    assert [r['ticker'] for r in result['items']]==['EUR']
    assert result['blocked_currency']==[dict(ticker='NO_RF',currency='CHF',reason='MISSING_CURRENCY_RF')]
    assert result['shortfall']=={'EUROPE':5,'USA':3,'EMERGING':1}
    assert len(research_queue([bad],10,{'CHF':.01})['items'])==1


def test_final_screen_uses_all_draw_statistics_and_canonical_mos_not_exported_subset():
    r=evaluate_analysis(issuer(),full_analysis())
    assert r['valuation']['model_fragility']==.20  # Truncated sample would wrongly give 100%.
    assert r['valuation']['margin_of_safety']==pytest.approx(.30)
    assert r['quantitative_eligible'] and r['research_style']=='VALUE'
    assert r['decision']=='RESEARCH_ONLY' and r['automated_purchase_allowed'] is False


@pytest.mark.parametrize('change,reason',[
    ('convergence','MC_NOT_CONVERGED'),('missing_mc','VALUATION_MC_UNAVAILABLE'),
    ('quantile','MC_QUANTILE_ORDER'),('rejection','MC_REJECTION'),('fragility','MODEL_FRAGILITY'),
    ('critical','KNOWN_CRITICAL_BUSINESS_FAIL'),('math','MATH_CHECKPOINT_FAIL'),('cross','CROSS_LAYER_FAIL'),
    ('risk','HISTORICAL_RISK_UNAVAILABLE')])
def test_quantitative_gate_is_not_bypassed_by_a_high_target(change,reason):
    full=full_analysis();m=full['layers']['4']['metrics']
    if change=='convergence':m['numerical_checkpoints'][-1]['converged']=False
    elif change=='missing_mc':full['layers'].pop('4')
    elif change=='quantile':m['percentiles']['p10']=200
    elif change=='rejection':m['rejected_fraction']=.15
    elif change=='fragility':m['fragility']=.9
    elif change=='critical':full['business_quality']['criteria'].append(dict(id='Q16',status='FAIL'))
    elif change=='math':full['checkpoints']=[dict(code='EV_BRIDGE',status='FAIL')]
    elif change=='cross':full['nodes']=[dict(node='V-09',status='FAIL')]
    elif change=='risk':full['quant']['status']='IRREGULAR_SERIES_REVIEW'
    result=evaluate_analysis(issuer(),full)
    assert not result['quantitative_eligible'] and reason in result['filter_failures']
    if change=='cross':assert result['failed_cross_layer_nodes']==['V-09']


def test_fair_priced_quality_can_be_large_without_being_mislabelled_value():
    full=full_analysis();full['price']=90
    full['business_quality']['criteria'][-1]['status']='FAIL' # Below separate 30% VALUE threshold.
    r=evaluate_analysis(issuer(),full)
    assert r['quantitative_eligible'] and not r['value_candidate'] and r['research_style']=='LARGE'
    r=evaluate_analysis(issuer(),full,{'min_margin_of_safety':.30})
    assert not r['quantitative_eligible'] and 'MARGIN_OF_SAFETY' in r['filter_failures']


def test_constrained_selection_finds_full_feasible_list_where_greedy_fails():
    def rows(region,style,n,score):
        return [dict(ticker=region+style+str(i),region=region,research_style=style,rank_score=score-i,quantitative_eligible=True) for i in range(n)]
    records=rows('EUROPE','VALUE',6,100)+rows('EUROPE','LARGE',2,60)+rows('EUROPE','SMALL_MID',2,50)+rows('USA','VALUE',3,40)+rows('EMERGING','VALUE',1,30)
    r=select_shortlist(records,10)
    assert len(r['items'])==10 and sum(r['region_shortfall'].values())==sum(r['style_shortfall'].values())==0
    assert len({i['ticker'] for i in r['items']})==10
    r=select_shortlist(records[:6],10)
    assert len(r['items'])==6 and r['region_shortfall']['USA']==3 and r['style_shortfall']['SMALL_MID']==2


def test_progressive_execution_replaces_failure_and_bounds_parallel_work():
    from api.discovery_jobs import execute_research
    queue=[dict(ticker='FAILED',region='EUROPE'),dict(ticker='USA',region='USA'),dict(ticker='GOOD',region='EUROPE')]
    active=0;peak=0;lock=Lock()
    def researcher(candidate,request,cache):
        nonlocal active,peak
        with lock:active+=1;peak=max(peak,active)
        time.sleep(.015)
        with lock:active-=1
        good=candidate['ticker']!='FAILED'
        return dict(**candidate,status='COMPLETE' if good else 'UNAVAILABLE',rank_score=70,quantitative_eligible=good,
                    research_style='LARGE' if candidate['region']=='USA' else 'VALUE')
    result=dict(items=queue,prescreen={'eligible_count':3},research_sample={'items':queue,'blocked_currency':[]},deep_analyses=[])
    execute_research(result,{'deep_count':2},researcher=researcher)
    assert result['funnel']['attempted']==3 and result['funnel']['finalists']==2
    assert peak==2 and result['stop_reason']=='TARGET_REACHED'


def test_cache_reuse_requires_identical_analysis_request(monkeypatch):
    from api import discovery_jobs as jobs
    from api.desktop import AnalysisRequest
    row=issuer();request={'simulations':5000,'rf_by_currency':{},'filters':{}}
    full=full_analysis();full.update(snapshot={'config':{'simulations':5000,'equity_risk_premium':.02,'seed':42}},
                                   analysis_request=AnalysisRequest(ticker='ABC',simulations=5000,verify_sec=False).model_dump())
    monkeypatch.setattr(jobs,'analysis',lambda _:deepcopy(full))
    monkeypatch.setattr(jobs,'new_analysis',lambda _: (_ for _ in ()).throw(ValueError('A fresh request was needed')))
    assert jobs.research_candidate(row,request,{'ABC':['a'*32]})['cache_reused']
    full['analysis_request']['forecast_overrides']={'terminal_margin':.9}
    assert not jobs.research_candidate(row,request,{'ABC':['a'*32]})['cache_reused']


def test_fundamental_filters_use_canonical_five_year_cohorts_and_missing_does_not_pass():
    full=full_analysis();quality=full['business_quality']
    for key,status,value in [('Q02','COMPUTED',.03),('Q09','PASS',1.2),('Q16','PASS',1.5),('Q17','PASS',8)]:
        next(r for r in quality['criteria'] if r['id']==key).update(status=status,value=value)
    quality['metrics']={'roiic_3y':{'value':.15},'roiic_5y':{'value':None}}
    policy=dict(min_roic_spread=.02,min_roiic_3y=.10,min_fcf_conversion=1,max_net_debt_to_ebitda=2,min_interest_coverage=5)
    result=evaluate_analysis(issuer(),full,policy)
    assert result['quantitative_eligible'] and result['business_metrics']['roiic_3y']==.15
    result=evaluate_analysis(issuer(),full,dict(policy,min_roiic_5y=.10))
    assert 'MIN_ROIIC_5Y' in result['filter_failures']


def test_polling_observes_only_published_progress_snapshots(monkeypatch):
    from api import discovery_jobs as jobs
    from data import research_context
    identifier='a'*32
    monkeypatch.setattr(jobs,'JOBS',{identifier:{'id':identifier,'status':'running'}})
    monkeypatch.setattr(research_context,'build_research_context',lambda _: {'macro':{'status':'OK'}})
    monkeypatch.setattr(jobs,'discover',lambda **_: dict(items=[],prescreen={'eligible_count':0}))
    monkeypatch.setattr(jobs,'recent_analyses',lambda _: {})
    monkeypatch.setattr(jobs,'persist',lambda *args:None)
    def execute(result,request,cache,notify):
        result['deep_analyses'].append({'ticker':'UNPUBLISHED'})
        assert jobs.status(identifier)['result']['deep_analyses']==[]
        result['funnel']={'valued':0,'finalists':0}
        notify()
        assert jobs.status(identifier)['result']['deep_analyses']==[{'ticker':'UNPUBLISHED'}]
        # Response objects must not mutate the next client's result either.
        response=jobs.status(identifier);response['result']['deep_analyses'].clear()
        assert len(jobs.status(identifier)['result']['deep_analyses'])==1
    monkeypatch.setattr(jobs,'execute_research',execute)
    jobs.run(identifier,dict(pages=1,filters={},research_budget=0,deep_count=0,rf_by_currency={},reuse_recent=True))
    assert jobs.status(identifier)['status']=='complete'
