from copy import deepcopy
import numpy as np
import pandas as pd
import pytest
from financial_core.business_quality import build_business_quality,capitalize_research
from financial_core.advanced_business import factor_regression,FACTOR_NAMES,covenant_stress

def example():
    rows=[]
    for i,year in enumerate(range(2019,2026)):
        v=dict(revenue=100+10*i,ebit=20+2*i,income_tax=4+.4*i,pretax_income=16+1.6*i,net_income=12+1.2*i,
            operating_cashflow=22+2*i,capex=5,depreciation=4,assets=200+10*i,common_equity=100+10*i,equity=100+10*i,debt=30,cash=20,
            current_assets=80+3*i,current_liabilities=40,current_debt=10,interest=2,receivables=20+i,inventory=15,trade_payables=10,gross_profit=60+6*i,sbc=2)
        rows.append(dict(period=f'{year}-12-31',currency='EUR',values={k:dict(value=value,source='https://issuer.example/annual/'+str(year)) for k,value in v.items()}))
    return dict(status='COMPLETE',price=70,currency='EUR',data=dict(statements=rows,fundamentals={'report_type':'industrial'}),layers={'2':{'metrics':{'scenarios':{'base':{'target_price':100}}}},'3':{'metrics':{'wacc':.1}}})

def test_period_math_and_unknown_qualitative_evidence_are_distinct():
    q=build_business_quality(example());c={r['id']:r for r in q['criteria']}
    assert len(c)==62 and c['Q01']['status']=='UNKNOWN' and c['S01']['status']=='UNKNOWN'
    assert c['Q29']['value']==pytest.approx(.3) and c['Q29']['status']=='PASS'
    h=q['annual_history'];assert h[-1]['nopat']==24
    assert q['metrics']['roiic_3y']['value']==pytest.approx((24-19.5)/30)
    assert h[-1]['roic']==pytest.approx(24/165)
    assert c['Q09']['value']==pytest.approx(sum(22+2*i-5 for i in range(2,7))/sum(12+1.2*i for i in range(2,7)))
    assert abs(q['metrics']['dupont_5']['reconciliation_error'])<1e-12
    assert q['metrics']['cash_cycle']['ccc']==pytest.approx(((25.5/160)+(15/64)-(10/64))*365)
    assert q['decision']=='REVIEW_CANDIDATE' and not q['automated_purchase_allowed']

def test_gap_or_currency_change_never_becomes_five_year_conversion():
    result=example();result['data']['statements'].pop(-3)
    q=build_business_quality(result);assert next(c for c in q['criteria'] if c['id']=='Q09')['status']=='UNKNOWN'
    assert q['period_errors']
    result=example();result['data']['statements'][-1]['currency']='USD'
    assert len(build_business_quality(result)['annual_history'])==1

def test_negative_or_near_zero_delta_ic_does_not_publish_explosive_roiic():
    result=example()
    for row in result['data']['statements']:row['values']['common_equity']['value']=100;row['values']['equity']['value']=100
    assert build_business_quality(result)['metrics']['roiic_5y']['value'] is None

def test_duplicate_fiscal_reports_are_not_treated_as_another_year():
    r=example();r['data']['statements'].append(deepcopy(r['data']['statements'][-1]))
    q=build_business_quality(r)
    assert q['annual_history']==[] and q['period_errors']

def test_group_nopat_does_not_use_common_equity_without_minorities():
    r=example()
    for row in r['data']['statements']:
        row['values'].pop('equity');row['values']['common_equity']['value']=1
    q=build_business_quality(r);assert q['annual_history'][-1]['invested_capital'] is None

def test_intangibles_vintage_arithmetic_and_no_silent_sga_capitalization():
    r=capitalize_research([10,10,10,10],3,20,100)
    assert r['research_asset']==pytest.approx(20)
    assert r['amortization']==10 and r['adjusted_ebit']==20 and r['adjusted_invested_capital']==120
    with pytest.raises(ValueError):capitalize_research([10],3,20,100)

def test_factor_hac_matches_independent_statsmodels_and_requires_real_dates():
    sm=pytest.importorskip('statsmodels.api');from statsmodels.stats.sandwich_covariance import cov_hac
    rng=np.random.default_rng(86);x=rng.normal(0,.02,(100,6));noise=rng.normal(0,.005,100);rf=np.ones(100)*.002
    y=.001+x@np.arange(1,7)*.1+noise+rf;dates=pd.date_range('2016-01-31',periods=100,freq='ME').astype(str).tolist()
    r=factor_regression(y,x,rf,dates=dates,names=FACTOR_NAMES)
    fitted=sm.OLS(y-rf,sm.add_constant(x)).fit();cov=cov_hac(fitted,nlags=3)
    assert r['alpha_monthly']==pytest.approx(fitted.params[0]);assert r['alpha_hac_se']==pytest.approx(np.sqrt(cov[0,0]),rel=1e-9)
    with pytest.raises(ValueError):factor_regression(y,x,rf,dates=dates[::-1],names=FACTOR_NAMES)
    with pytest.raises(ValueError):factor_regression(y,x,rf,dates=dates,names=FACTOR_NAMES,currency='EUR')

def test_covenant_stress_uses_floating_debt_and_actual_limits():
    r=covenant_stress(revenue=100,variable_cost_ratio=.4,fixed_cost=30,da=5,debt=60,cash=10,interest=2,floating_fraction=.5,max_leverage=3,min_coverage=5)
    assert r['joint_shock']['ebitda']==pytest.approx(18)
    assert r['joint_shock']['interest']==pytest.approx(2.9)
    assert r['joint_shock']['breach'] and r['first_grid_breach'] is not None
