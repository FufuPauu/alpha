from copy import deepcopy
from datetime import date,timedelta
import pytest
from financial_core.company_facts import build_company_facts,apply_investment_gate
from financial_core.company_screening import evaluate_analysis,ScreeningFilters
from valuation.models import DCFAssumptions
from data.forecast_inputs import annual_forecasts


def company(cfo=1,ni=10,capex=3):
    rows=[]
    for year in range(2021,2026):
        values=dict(revenue=100,net_income=ni if year==2025 else 10,common_net_income=10,operating_cashflow=cfo if year==2025 else 10,
                    capex=capex,cash=5,short_term_investments=1,receivables=10,current_assets=30,current_liabilities=20,
                    assets=100,liabilities=60,equity=40,common_equity=40,debt=20,ebit=15,gross_profit=30)
        rows.append(dict(period=f'{year}-12-31',currency='EUR',values={k:dict(value=v,currency='EUR',period=f'{year}-12-31',unit='currency',source='https://issuer.example/annual') for k,v in values.items()}))
    return dict(currency='EUR',data={'statements':rows,'fundamentals':{'report_type':'industrial','market_cap':200},'forecast_reconciliation':{'status':'PASS'}},final={'rating':'BUY','target_price':100})


def test_cash_deterioration_needs_margin_corroboration_not_just_small_earnings_denominator():
    r=build_company_facts(company())
    assert r['cash_conversion']['status']=='SEVERE'
    assert r['cash_conversion']['latest_conversion']==.1
    assert r['cash_conversion']['baseline_conversion']==1
    assert r['cash_conversion']['cfo_margin_change']==pytest.approx(-.09)
    assert r['cash_conversion']['working_capital_cause']=='NOT_ESTABLISHED'
    r=build_company_facts(company(cfo=10,ni=100))
    assert r['cash_conversion']['status']=='REVIEW' # Conversion falls; CFO margin did not.
    r=build_company_facts(company(cfo=10,capex=50))
    assert r['cash_conversion']['status']=='NO_RULE_ALERT' # Expansion capex is not CFO deterioration.
    assert r['metrics']['fcf_margin']['value']==-.4


def test_cash_loss_loss_making_earnings_and_cohort_gaps_are_not_confused():
    assert build_company_facts(company(cfo=-1))['cash_conversion']['status']=='SEVERE'
    assert build_company_facts(company(ni=-1))['cash_conversion']['status']=='NOT_MEANINGFUL_WITH_LOSS_OR_MISSING'
    r=company();r['data']['statements'][-2]['currency']='USD'
    assert build_company_facts(r)['cash_conversion']['status']=='INSUFFICIENT_DATA'
    r=company();r['data']['statements'][1]['values'].pop('operating_cashflow')
    assert build_company_facts(r)['cash_conversion']['status']=='INSUFFICIENT_DATA'


def test_liquidity_definitions_are_strict_and_sources_follow_the_operands():
    full=company();facts=build_company_facts(full);m=facts['metrics']
    assert m['current_ratio']['value']==1.5
    assert m['quick_ratio']['value']==.8
    assert m['cash_ratio']['value']==.3
    assert m['cash_only_ratio']['value']==.25
    assert m['price_earnings']['value']==20
    assert all(i['period']=='2025-12-31' and i['source'] for i in m['quick_ratio']['inputs'])
    full['data']['statements'][-1]['values'].pop('short_term_investments')
    m=build_company_facts(full)['metrics']
    assert m['quick_ratio']['value'] is None and m['cash_ratio']['value'] is None
    assert m['cash_only_ratio']['value']==.25


def test_mixed_currency_units_and_balance_identity_are_independently_checked():
    r=company();r['data']['statements'][-1]['values']['cash']['currency']='USD'
    assert build_company_facts(r)['metrics']['quick_ratio']['value'] is None
    r=company();r['data']['statements'][-1]['values']['current_assets']['unit']='shares'
    assert build_company_facts(r)['metrics']['current_ratio']['value'] is None
    r=company();r['data']['statements'][-1]['values']['equity']['value']=50
    assert build_company_facts(r)['balance_check']['status']=='FAIL'
    r=company();r['data']['statements'].append(deepcopy(r['data']['statements'][-1]))
    assert build_company_facts(r)['cohort_errors'] and build_company_facts(r)['metrics']['current_ratio']['value'] is None


def test_bank_is_not_approved_by_industrial_liquidity_or_cashflow_ratios():
    r=company();r['data']['fundamentals']['report_type']='banking'
    f=build_company_facts(r)
    assert f['metrics']['current_ratio']['status']=='NOT_APPLICABLE'
    assert f['cash_conversion']['status']=='NOT_APPLICABLE'


def test_evidence_gate_counts_only_unique_passes_with_sources_and_periods():
    r=company(cfo=10)
    criteria=[dict(id=f'Q{i:02}',status='PASS',sources=['https://issuer.example/annual'],periods=['2025-12-31']) for i in range(1,30)]
    r['business_quality']={'criteria':criteria,'decision':'REVIEW_CANDIDATE'}
    apply_investment_gate(r)
    assert r['investment_gate']['documented_passes']==29 and r['investment_gate']['status']!='BLOCKED'
    for item in criteria[2:]:item['status']='COMPUTED'
    criteria.append(deepcopy(criteria[0]))
    apply_investment_gate(r)
    assert r['investment_gate']['documented_passes']==2 and r['final']['rating']=='UNRATED'
    assert r['final']['target_price']==100 # A conditional calculation is not a recommendation.
    assert ScreeningFilters(min_passed_criteria=3).min_passed_criteria==3


def test_29_passes_never_override_severe_cash_deterioration():
    r=company();r['business_quality']={'criteria':[dict(id=str(i),status='PASS',sources=['a'],periods=['2025-12-31']) for i in range(29)],'decision':'REVIEW_CANDIDATE'}
    apply_investment_gate(r)
    assert 'SEVERE_CASH_CONVERSION_DETERIORATION' in r['investment_gate']['reasons']


def forecast_data(values=(100,110),estimate=121,age=0):
    rows=[dict(period=f'{2024+i}-12-31',currency='USD',values={'revenue':{'value':v},'ebit':{'value':v*.2}}) for i,v in enumerate(values)]
    point=dict(fiscalLabel='2026',isReported=False,estimateDate=(date.today()-timedelta(days=age)).isoformat(),estCount=5,estMedian=estimate)
    return dict(statements=rows,consensus_estimates={'currency':'USD','fields':[{'code':'revenue','unit':'money','points':[point]}]})


def test_year1_rejects_an_unexplained_jump_and_keeps_its_raw_evidence():
    data=forecast_data(estimate=1100);m=DCFAssumptions(currency='USD',revenue0=110,growth=[.1]*5)
    out=annual_forecasts(m,data,5);check=data['forecast_reconciliation']
    assert out.growth[0]==pytest.approx(.1) and check['projected_year1_revenue']==pytest.approx(121)
    assert check['status']=='REVIEW_REQUIRED'
    assert check['rejected_estimates'][0]['raw_estimate']==1100
    with pytest.raises(ValueError):annual_forecasts(DCFAssumptions(currency='USD',revenue0=11),forecast_data(),5)


def test_forecast_selects_latest_dated_consensus_and_rejects_conflicts_and_staleness():
    m=DCFAssumptions(currency='USD',revenue0=110,growth=[.1]*5)
    data=forecast_data(age=181);annual_forecasts(m,data,5)
    assert data['forecast_basis']['consensus_years_used']==0
    data=forecast_data();point=data['consensus_estimates']['fields'][0]['points'][0]
    data['consensus_estimates']['fields'][0]['points'].insert(0,dict(point,estimateDate=(date.today()-timedelta(days=10)).isoformat(),estMedian=120))
    out=annual_forecasts(m,data,5);assert out.growth[0]==pytest.approx(.1)
    data['consensus_estimates']['fields'][0]['points'].append(dict(point,estMedian=150))
    annual_forecasts(m,data,5)
    assert data['forecast_basis']['consensus_years_used']==0
    assert any(r['reason']=='CONFLICTING_SAME_DATE_ESTIMATES' for r in data['forecast_reconciliation']['rejected_estimates'])


def test_macro_does_not_confuse_quote_currency_and_issuer_geography(monkeypatch):
    from data import research_context as context
    monkeypatch.setattr(context,'_series',lambda *args:dict(status='OK',value=2,source='official',date='2026-10-01'))
    monkeypatch.setattr(context,'sector_context',lambda _:dict(status='UNAVAILABLE'))
    uk=context.build_research_context({'currency':'EUR','company_profile':{'country':'United Kingdom'}})['macro']
    cn=context.build_research_context({'currency':'USD','company_profile':{'country':'China'}})['macro']
    de=context.build_research_context({'currency':'EUR','company_profile':{'country':'Germany'}})['macro']
    assert uk['status']==cn['status']=='REFERENCE_ONLY' and not uk['jurisdiction_match']
    assert de['jurisdiction_match'] and de['status']=='OK'
