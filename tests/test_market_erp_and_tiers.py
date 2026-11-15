from dataclasses import replace
from datetime import date,timedelta
from io import BytesIO
import pytest
from openpyxl import load_workbook
from data import equity_premium as premiums
from financial_core.company_facts import research_tier,apply_investment_gate
from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.pipeline import analyze
from valuation.engine import value_model
from layers.layer_3_cost_capital import capital_inputs


def table_html():
    return f'''Last updated: {date.today().strftime('%B %d, %Y')}
    <table><tr><td>Country</td><td>Rating</td><td>Default</td><td>Country Risk Premium</td><td>Equity Risk Premium</td></tr>
    <tr><td>United States</td><td>Aa1</td><td>0.2%</td><td>0.2%</td><td>4.2%</td></tr>
    <tr><td>Spain</td><td>A</td><td>1%</td><td>1.5%</td><td>5.5%</td></tr>
    <tr><td>Germany</td><td>Aaa</td><td>0%</td><td>0%</td><td>4%</td></tr></table>'''


def test_documented_erp_has_date_country_and_separate_components(monkeypatch):
    parsed=premiums.parse_premiums(table_html())
    monkeypatch.setattr(premiums,'load_premiums',lambda _:parsed)
    erp=premiums.resolve_premium({'currency':'USD'},country='ES')
    assert erp['mature_erp']==pytest.approx(.04)
    assert erp['country_risk_premium']==.015 and erp['total_erp']==.055
    assert erp['country']=='Spain' and erp['publication_date']==date.today().isoformat()
    assert premiums.resolve_premium({},manual=.02)['country_risk_premium']==0
    with pytest.raises(ValueError):premiums.resolve_premium({'currency':'USD'}) # Currency never substitutes domicile.
    with pytest.raises(ValueError):premiums.resolve_premium({},country='unknown')


def test_source_drift_and_future_dating_do_not_silently_fall_back_to_two_percent():
    with pytest.raises(ValueError):premiums.parse_premiums(table_html().replace('Country Risk Premium','Different column'))
    future=date.today()+timedelta(days=30)
    with pytest.raises(ValueError):premiums.parse_premiums(table_html().replace(date.today().strftime('%B %d, %Y'),future.strftime('%B %d, %Y')))


def test_country_risk_is_added_once_and_reconciles_engine_and_l3():
    ctx=demo_context(ValuationConfig(simulations=100))
    model=replace(ctx.assumptions,rf=.03,erp=.04,beta_levered=2,target_d_e=None,country_risk_premium=.015)
    result=value_model(model);cap=capital_inputs(model).calculate()
    assert cap['ke']==pytest.approx(.03+2*.04+.015)
    assert result.ke==pytest.approx(cap['ke']) and result.wacc==pytest.approx(cap['wacc'])


def test_excel_capm_formula_contains_country_premium_and_cached_value_matches():
    from reports.company_workbook import build_company_workbook
    ctx=demo_context(ValuationConfig(simulations=100));ctx.assumptions=replace(ctx.assumptions,country_risk_premium=.015)
    result=analyze(ctx);content=build_company_workbook(result)
    formulas=load_workbook(BytesIO(content),data_only=False);cached=load_workbook(BytesIO(content),data_only=True)
    assert 'B54' in formulas['07_Coste_Capital']['B11'].value
    assert cached['01_Inputs']['B54'].value==.015
    assert cached['07_Coste_Capital']['B11'].value==pytest.approx(result['layers']['3']['metrics']['ke'])


def reviewed_company():
    criteria=[dict(id=str(i),status='PASS',sources=['https://issuer.example/annual'],periods=['2025-12-31']) for i in range(4)]
    return dict(status='COMPLETE',business_quality={'criteria':criteria,'summary':{'critical_pending':[]},'decision':'REVIEW_CANDIDATE'},
        data={'forecast_reconciliation':{'status':'PASS'}},final={'rating':'BUY','target_price':100})


def test_provisional_is_not_validated_by_high_scores_or_an_external_model_label():
    result=reviewed_company();apply_investment_gate(result)
    assert result['research_validation']['status']=='PROVISIONAL' and result['final']['rating']=='UNRATED'
    result['data']['thesis_review']={'status':'EXTERNAL_BOT_REVIEW','reviewer':'a model'}
    assert research_tier(result)['status']=='PROVISIONAL'


def test_scoped_documentary_review_can_validate_without_fabricating_criterion_passes():
    result=reviewed_company();pending=research_tier(result)['pending']
    result['data']['thesis_review']=dict(status='CORROBORATED',reviewer='Identified analyst',reviewed_at=date.today().isoformat(),
        scope=['company','sector','qualitative'],source_checks=[dict(status='CORROBORATED',source='https://issuer.example/annual'),dict(status='CORROBORATED',source='https://regulator.example/filing')],
        accepted_limits={key:'Reviewed limitation with explicit documented scope.' for key in pending})
    apply_investment_gate(result)
    assert result['research_validation']['status']=='VALIDATED'
    assert result['final']['rating']=='BUY' and result['final']['actionable'] is False
    result['checkpoints']=[{'status':'FAIL'}];apply_investment_gate(result)
    assert result['research_validation']['status']=='BLOCKED' and result['final']['rating']=='UNRATED'


def test_approved_broad_search_defaults_to_five_pages_from_zero_and_documented_erp():
    from api.paper_manager import DiscoveryRequest
    request=DiscoveryRequest()
    assert request.pages==5 and request.restart_universe and request.erp is None
    assert DiscoveryRequest(erp=.02).erp==.02
    with pytest.raises(ValueError):DiscoveryRequest(erp=False)


def test_final_review_creates_a_revision_preserving_original_numbers_and_unknowns(monkeypatch):
    from copy import deepcopy
    from fastapi.testclient import TestClient
    from api.app import create_app
    from api import desktop
    original=reviewed_company();original.update(id='a'*32,snapshot={'data':deepcopy(original_data:={'forecast_reconciliation':{'status':'PASS'}})},downloads={'pdf':'old'})
    saved=[]
    monkeypatch.setattr(desktop,'analysis',lambda _:deepcopy(original))
    monkeypatch.setattr(desktop,'persist',lambda r,*args:saved.append(deepcopy(r)))
    limits={item:'Reviewed limitation, accepted explicitly within this documentary scope.' for item in research_tier(original)['pending']}
    checks=[dict(source=url,date=date.today().isoformat(),status='CORROBORATED',excerpt='An actual excerpt supplied by the identified reviewer for documentary comparison.',review_notes='Reviewed with contrary evidence and the stated limitations.') for url in ['https://issuer.example/report','https://regulator.example/report']]
    with TestClient(create_app()) as client:
        response=client.post('/desk/manager/thesis_review/'+'a'*32,json=dict(reviewer='Reviewer Name',source_checks=checks,accepted_limits=limits))
        assert response.status_code==200,response.text
        assert response.json()['research_validation']['status']=='VALIDATED'
        assert saved[0]['parent_analysis_id']=='a'*32 and saved[0]['final']['target_price']==100
        assert original['data']==original_data and saved[0]['business_quality']['criteria']==original['business_quality']['criteria']
        checks[1]['source']=checks[0]['source']
        assert client.post('/desk/manager/thesis_review/'+'a'*32,json=dict(reviewer='Reviewer Name',source_checks=checks)).status_code==400
