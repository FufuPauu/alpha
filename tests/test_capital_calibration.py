"""Independent identities, applicability gates and chronological calibration."""
from dataclasses import replace
from datetime import date
import numpy as np
import pytest
import requests
from data import capital_benchmarks as cb
from data.forecast_inputs import annual_forecasts
from layers.layer_3_cost_capital import run as capital
from layers.layer_4_stochastic import run as stochastic
from layers.layer_2_fundamental import run as fundamental
from valuation.demo import demo_context
from valuation.models import DCFAssumptions
from config.valuation import ValuationConfig
from data.free_sources import PublicDataClient


def table(kind):
    common=dict(source=cb.SOURCES[kind],publication_date=date.today().isoformat(),rows=[])
    common['rows']=([dict(industry='Semiconductor',firms=100,beta_unlevered=1.2)] if kind=='sector' else
        [dict(lower=-100000,upper=1.999999,rating='B',spread=.05),dict(lower=2,upper=100000,rating='A',spread=.01)])
    return common


def inputs():
    m=replace(DCFAssumptions(),currency='USD',equity_value_market=20e9,debt_value_market=10e9,
        beta_levered=1.,rf=.03,tax_rate=.25,target_d_e=.2)
    d=dict(issuer_country_code='US',company_profile=dict(industry='Semiconductors'),fundamentals=dict(fiscal_period='2025-12-31'),
        statements=[dict(period='2025-12-31',currency='USD',values=dict(ebit=dict(value=200),interest=dict(value=100)))])
    return m,d


def test_sector_relevering_and_credit_boundary_use_exact_dated_fiscal_close(monkeypatch):
    monkeypatch.setattr(cb,'load_table',lambda kind,refresh=False:table(kind))
    m,d=inputs();r=cb.capital_contrasts(m,d)
    # Sector unlevered beta -> current leverage -> target leverage, exactly once.
    expected_beta=1.2*(1+.75*.2)
    expected_ke=m.rf+expected_beta*m.erp+m.country_risk_premium
    expected=(expected_ke+.2*m.kd*.75)/1.2
    assert r['sector']['wacc']==pytest.approx(expected)
    assert r['credit']['indicative_kd']==pytest.approx(.04)
    assert r['credit']['synthetic_rating']=='A'
    d['statements'][0]['period']='2024-12-31'
    assert cb.capital_contrasts(m,d)['credit']['status']=='NOT_APPLICABLE'


@pytest.mark.parametrize('change',[dict(currency='EUR'),dict(equity_value_market=1e9)])
def test_us_large_credit_proxy_never_silently_applies_outside_scope(monkeypatch,change):
    monkeypatch.setattr(cb,'load_table',lambda kind,refresh=False:table(kind))
    m,d=inputs()
    assert cb.capital_contrasts(replace(m,**change),d)['credit']['status']=='NOT_APPLICABLE'


def test_source_failure_is_visible_and_does_not_invent_benchmarks(monkeypatch):
    def fail(*a,**k):raise requests.Timeout()
    monkeypatch.setattr(cb,'load_table',fail)
    m,d=inputs();r=cb.capital_contrasts(m,d)
    assert all(v['status']=='UNAVAILABLE' for v in r.values())
    with pytest.raises(ValueError,match='publication'):
        cb.parse_table('<table><tr><td>1.2</td></tr></table>','sector')


def test_capital_stresses_follow_independent_analytic_wacc_derivatives():
    ctx=demo_context();ctx.assumptions=replace(ctx.assumptions,target_d_e=.5,country_risk_premium=.012)
    r=capital(ctx);m=ctx.assumptions
    rf=next(x for x in r.metrics['sensitivity_scenarios'] if x['driver']=='risk_free_rate' and x['shock']>0)
    kd=next(x for x in r.metrics['sensitivity_scenarios'] if x['driver']=='cost_of_debt' and x['shock']>0)
    assert rf['delta_wacc']==pytest.approx(.01/1.5)
    assert kd['delta_wacc']==pytest.approx(.01*.5*(1-m.tax_rate)/1.5)
    assert 'wacc_p95' not in r.metrics


def annual_history():
    rows=[];revenue=100.
    for i,year in enumerate(range(2013,2026)):
        revenue*=1+.03+i*.007
        rows.append(dict(period=f'{year}-12-31',currency='USD',values=dict(
            revenue=dict(value=revenue),ebit=dict(value=revenue*(.1+i*.004)))))
    return list(reversed(rows))


def test_rolling_calibration_never_uses_future_observations_and_does_not_span_missing_ebit():
    rows=annual_history();model=DCFAssumptions(currency='USD',revenue0=rows[0]['values']['revenue']['value'])
    data=dict(statements=rows);annual_forecasts(model,data,8)
    original=np.asarray(data['dcf_driver_calibration']['walk_forward_errors']).copy()
    assert len(original)==9
    cal=data['dcf_driver_calibration']
    assert np.asarray(cal['actuals'])-np.asarray(cal['predictions'])==pytest.approx(original)
    assert np.asarray(cal['residuals']).mean(axis=0)==pytest.approx(np.zeros(2),abs=1e-12)
    rows[0]['values']['ebit']['value']*=1.5
    annual_forecasts(model,data,8)
    assert np.asarray(data['dcf_driver_calibration']['walk_forward_errors'])[:-1]==pytest.approx(original[:-1])
    rows[4]['values'].pop('ebit')
    annual_forecasts(model,data,8)
    assert 'dcf_driver_calibration' not in data  # stale prior calibration is removed


def test_numerical_convergence_is_separate_from_predictive_validation():
    ctx=demo_context(ValuationConfig(simulations=1000));ctx.results[3]=capital(ctx);ctx.results[2]=fundamental(ctx)
    r=stochastic(ctx)
    lo,hi=r.metrics['fragility_sampling_ci95']
    assert 0<=lo<=r.metrics['fragility']<=hi<=1
    assert r.metrics['calibration_diagnostics']['predictive_validation']=='NOT_ESTABLISHED'


def test_fred_percent_conversion_missing_days_and_official_fallback(monkeypatch,tmp_path):
    today=date.today().isoformat()
    class Response:
        text='observation_date,DGS10\n'+today+',4.25\n2000-01-01,.\n'
        content=text.encode()
        def raise_for_status(self):pass
    monkeypatch.setattr('data.free_sources.requests.get',lambda *a,**k:Response())
    def fail(*a,**k):raise requests.Timeout()
    monkeypatch.setattr(PublicDataClient,'treasury_rate',fail)
    result=PublicDataClient(tmp_path).risk_free('USD')
    assert result['rate']==pytest.approx(.0425)
    assert result['date']==today and result['source']=='https://fred.stlouisfed.org/series/DGS10'


@pytest.mark.parametrize('csv',['observation_date,DGS10\n2099-01-01,4.2\n',
    'observation_date,DGS10\n2000-01-01,4.2\n','DATE,DGS10\n2026-01-01,4.2\n'])
def test_fred_rejects_future_stale_or_changed_schema(monkeypatch,csv):
    class Response:
        text=csv;content=csv.encode()
        def raise_for_status(self):pass
    monkeypatch.setattr('data.free_sources.requests.get',lambda *a,**k:Response())
    with pytest.raises(ValueError):PublicDataClient().fred_treasury_rate()


def test_excel_capital_inputs_and_audit_use_the_same_engine_values():
    from io import BytesIO
    import openpyxl
    from valuation.pipeline import analyze
    from reports.company_workbook import build_company_workbook
    ctx=demo_context(ValuationConfig(simulations=100))
    ctx.data['cost_of_debt_input']=dict(mode='SYNTHETIC_COVERAGE_PROXY',rate=ctx.assumptions.kd)
    result=analyze(ctx)
    workbook=openpyxl.load_workbook(BytesIO(build_company_workbook(result)),data_only=True)
    sheet=workbook['07_Coste_Capital']
    assert sheet['B12'].value==pytest.approx(result['layers']['3']['metrics']['kd'])
    assert sheet['B16'].value==pytest.approx(result['layers']['3']['metrics']['wacc'])
    assert sheet['B24'].value=='SYNTHETIC_COVERAGE_PROXY'
    assert sheet['C34'].value==pytest.approx(result['layers']['3']['metrics']['sensitivity_scenarios'][0]['wacc'])
