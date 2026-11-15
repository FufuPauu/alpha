from copy import deepcopy
import math
import pytest
from financial_core.accounting import financial_diagnostics


def accounts():
    result=[]
    for year,scale in [(2024,1),(2025,1.1)]:
        values=dict(revenue=100,assets=200,liabilities=100,equity=100,operating_cashflow=20,net_income=12,
            capex=5,current_assets=60,current_liabilities=30,long_term_debt=30,gross_profit=40,basic_shares=10,
            retained_earnings=40,ebit=18,interest=2,depreciation=4,debt=40,cash=10,ppe=60,receivables=15,sga=10)
        period=f'{year}-12-31'
        result.append(dict(period=period,currency='EUR',values={k:dict(value=v*scale,period=period,currency='EUR',unit='shares' if k.endswith('_shares') else 'currency') for k,v in values.items()}))
    return result


def test_diagnostics_are_order_independent_and_do_not_call_cash_after_capex_fcfe():
    rows=accounts()
    a=financial_diagnostics(rows,120,industrial=True)
    b=financial_diagnostics(list(reversed(rows)),120,industrial=True)
    assert a==b and a['period']=='2025-12-31'
    assert a['metrics']['cash_after_capex']==pytest.approx(16.5)
    assert 'fcf_to_equity_proxy' not in a['metrics']
    assert a['metrics']['altman_z']==pytest.approx(1.2*33/220+1.4*44/220+3.3*19.8/220+.6*120/110+110/220)


@pytest.mark.parametrize('bad',[float('nan'),float('inf'),True])
def test_bad_operands_do_not_create_false_solvency_scores(bad):
    rows=accounts();rows[-1]['values']['assets']['value']=bad
    answer=financial_diagnostics(rows,120,industrial=True)
    assert answer['metrics'].get('altman_z') is None
    assert answer['metrics'].get('beneish_m') is None
    assert answer['rejected_fields'][0]['field']=='assets'
    assert all(not isinstance(v,float) or math.isfinite(v) for v in answer['metrics'].values())


def test_duplicate_years_and_mixed_field_units_are_not_silently_accepted():
    rows=accounts();rows.append(deepcopy(rows[-1]))
    assert financial_diagnostics(rows,120,industrial=True)['status']=='INVALID_COHORT'
    rows=accounts();rows[-1]['values']['assets']['currency']='USD'
    assert financial_diagnostics(rows,120,industrial=True)['metrics'].get('altman_z') is None


def test_industrial_distress_models_are_inapplicable_to_banks_even_with_full_inputs():
    answer=financial_diagnostics(accounts(),120,industrial=True,financial=True)
    assert answer['status']=='NOT_APPLICABLE' and answer['metrics']=={}
