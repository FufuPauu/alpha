"""Report structure, evidence attribution and canonical mathematical magnitudes."""
from io import BytesIO
from copy import deepcopy
import re

import pytest

from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.pipeline import analyze
from reports.pdf_report import build_layer_report,build_financial_appendix
from reports.research_brief import build_research_brief,build_report_readiness,business_model_summary


def test_report_has_visual_synthesis_and_separate_raw_appendix():
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    report=build_layer_report(result)
    appendix=build_financial_appendix(result)
    assert 10<=len(re.findall(rb'/Type\s*/Page\b',report))<=15
    assert len(re.findall(rb'/Type\s*/Page\b',appendix))>=2
    pypdf=pytest.importorskip('pypdf')
    pages=pypdf.PdfReader(BytesIO(report)).pages
    texts=[p.extract_text() for p in pages]
    for required in ('Resumen ejecutivo','Perfil y modelo de negocio','Sector','Macro','Matemática','Proyecciones','DAFO','CAME','Conclusiones'):
        assert any(required in text for text in texts),required
    assert 'Anexo financiero' in pypdf.PdfReader(BytesIO(appendix)).pages[0].extract_text()
    assert all('Snapshot' in p.extract_text() for p in pages)


def test_annual_inferences_do_not_mix_two_year_gaps_or_bank_cashflows():
    def annual(year):return dict(period=f'{year}-12-31',currency='USD',values=dict(revenue=dict(value=100),ebit=dict(value=20),operating_cashflow=dict(value=-50),capex=dict(value=5)))
    r=dict(price=10,currency='USD',snapshot=dict(assumptions={}),data=dict(statements=[annual(2023),annual(2025)],fundamentals=dict(report_type='banking',roe=.1)),layers={'2':dict(metrics=dict(residual_income={'target_price':10})),'3':dict(metrics={'ke':.05})},final={})
    brief=build_research_brief(r)
    assert brief['facts']['revenue_growth'] is None
    assert not any('CFO' in item['text'] for item in brief['swot']['weaknesses'])
    assert all(ref in brief['evidence'] for group in brief['swot'].values() for item in group for ref in item['evidence'])


def test_incomplete_report_is_diagnostic_instead_of_fourteen_empty_pages():
    report=build_layer_report(dict(ticker='INDEX',currency='USD',price=100,status='PARTIAL',reason='No FY',data={'price_history':[]},layers={},final={}))
    assert len(re.findall(rb'/Type\s*/Page\b',report))==1


def test_readiness_distinguishes_math_from_missing_research_and_consensus():
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    readiness=build_report_readiness(result)
    criteria={c['id']:c for c in readiness['criteria']}
    assert criteria['model']['status']=='AVAILABLE'
    assert criteria['business']['status']=='MISSING'
    assert criteria['consensus']['status']=='MISSING'
    assert criteria['strategy']['status']=='MISSING'
    assert readiness['status']=='QUANTITATIVE_NOTE'
    assert readiness['covered']<readiness['total']
    assert any('consenso' in text for text in readiness['warnings'])
    result['checkpoints'].append(dict(check='broken_identity',status='FAIL'))
    assert build_report_readiness(result)['status']=='BLOCKED'


def test_bank_summary_uses_financial_business_not_incidental_profile_keywords():
    description='The bank provides deposits and loans. Subsidiaries include software, automotive and energy storage businesses.'
    summary=business_model_summary(dict(company_profile=dict(description=description,industry='Banks - Diversified',sector='Financial Services')),bank=True)
    assert summary['activities']==['intermediación y servicios financieros']
    assert description not in summary['summary']
    assert 'vehículos' not in summary['summary']


def test_positive_net_debt_alone_is_not_a_weakness_or_an_insolvency_conclusion():
    def annual(year,revenue):
        return dict(period=f'{year}-12-31',currency='USD',values={key:dict(value=v) for key,v in dict(revenue=revenue,ebit=20,depreciation=10,net_income=30,operating_cashflow=40,capex=10).items()})
    result=dict(currency='USD',price=10,snapshot=dict(assumptions={}),data=dict(fundamentals=dict(debt=5,cash=1),statements=[annual(2024,100),annual(2025,110)]),layers={'2':dict(metrics={})},final={})
    brief=build_research_brief(result)
    assert brief['facts']['net_debt_ebitda']==pytest.approx(4/30)
    assert not any('deuda neta' in row['text'].lower() for row in brief['swot']['weaknesses'])


def test_financial_pdf_scaling_is_identical_for_absolute_and_million_inputs():
    pypdf=pytest.importorskip('pypdf')
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    def annual(year,revenue):
        return dict(period=f'{year}-12-31',currency='USD',values={key:dict(value=v) for key,v in dict(revenue=revenue,ebit=200,depreciation=30,net_income=150,operating_cashflow=250,capex=50,assets=2000,common_equity=700).items()})
    result['snapshot']['assumptions']['amount_unit']='millions'
    result['snapshot']['data']['statements']=[annual(2024,1000),annual(2025,1090)]
    result['snapshot']['data']['fundamentals'].update(debt=500,cash_and_liquid_investments=100)
    million_pages=pypdf.PdfReader(BytesIO(build_layer_report(result))).pages
    absolute=deepcopy(result);absolute['snapshot']['assumptions']['amount_unit']='absolute'
    for row in absolute['snapshot']['data']['statements']:
        for item in row['values'].values():item['value']*=1e6
    for key in ('debt','cash_and_liquid_investments'):absolute['snapshot']['data']['fundamentals'][key]*=1e6
    absolute_pages=pypdf.PdfReader(BytesIO(build_layer_report(absolute))).pages
    for index in (5,6):
        assert million_pages[index].extract_text()==absolute_pages[index].extract_text()
    assert '1.090,0' in million_pages[5].extract_text()


def test_main_pdf_uses_human_labels_and_documents_evidence_gaps():
    pypdf=pytest.importorskip('pypdf')
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    result['final']['decision_status']='REVIEW_REQUIRED'
    text='\n'.join(p.extract_text() for p in pypdf.PdfReader(BytesIO(build_layer_report(result))).pages)
    assert 'Evidencia documentada' in ' '.join(text.split())
    assert 'investigación parcial' in text
    assert 'REVIEW_REQUIRED' not in text
    assert 'historical_bootstrap' not in text
