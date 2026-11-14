from io import BytesIO
from fastapi.testclient import TestClient
from pypdf import PdfReader
from api.app import create_app
from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.pipeline import analyze
from reports.pdf_report import build_layer_report

def test_quality_is_shared_by_orchestrator_and_all_report_exports():
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    assert result['business_quality']['version']=='business-quality-v2'
    assert len(result['business_quality']['criteria'])==62
    assert result['valuation_explanation']['model_base_price']>0
    pdf=PdfReader(BytesIO(build_layer_report(result)))
    assert 15<=len(pdf.pages)<=30
    text=' '.join(p.extract_text() for p in pdf.pages)
    for row in result['business_quality']['criteria']:assert row['id'] in text

def test_discovery_request_does_not_accept_nan_currency_assumptions():
    with TestClient(create_app()) as client:
        result=client.post('/desk/manager/discover',json=dict(pages=1,deep_count=0,rf_by_currency={'GBP':1.5}))
        assert result.status_code==400
        assert client.post('/desk/manager/discover',json=dict(pages=999,deep_count=0)).status_code==422
        assert client.post('/desk/manager/discover',json=dict(deep_count=10,research_budget=5)).status_code==422
        invalid_country=client.post('/desk/manager/discover',json=dict(deep_count=0,filters={'countries':['JP']}))
        assert invalid_country.status_code==400 and 'universo' in invalid_country.json()['detail']

def test_qualitative_review_is_versioned_and_never_becomes_machine_pass(monkeypatch,tmp_path):
    from api import desktop
    from datetime import datetime,timezone
    monkeypatch.setattr(desktop,'CACHE',tmp_path)
    original=analyze(demo_context(ValuationConfig(simulations=100)))
    identifier=desktop.persist(original,'equity')
    with TestClient(create_app()) as client:
        reply=client.post('/desk/manager/evidence/'+identifier,json=dict(criterion='S01',claim='An analyst interpretation requiring verification',counterevidence='Contrasting statement in the prior shareholder letter',source='https://issuer.example/annual',date=datetime.now(timezone.utc).isoformat()))
        assert reply.status_code==200,reply.text
        revised=reply.json();criterion=next(r for r in revised['quality']['criteria'] if r['id']=='S01')
        assert criterion['status']=='REVIEW' and criterion['analyst_evidence']['origin']=='ANALYST_ASSERTION_UNVERIFIED'
        assert revised['quality']['decision']=='RESEARCH_ONLY'
        child=client.get('/desk/analyses/'+revised['id']).json()
        assert child['parent_analysis_id']==identifier
        assert child['final']['target_price']==original['final']['target_price']
        assert desktop.captured(identifier,'equity')['result']['business_quality']['criteria'][-15]['status']=='UNKNOWN'

def test_discovery_can_be_restored_after_server_job_memory_is_empty(monkeypatch,tmp_path):
    from api import desktop,discovery_jobs
    monkeypatch.setattr(desktop,'CACHE',tmp_path);monkeypatch.setattr(discovery_jobs,'JOBS',{})
    identifier=desktop.persist(dict(items=[],deep_analyses=[],coverage=[]),'discovery')
    with TestClient(create_app()) as client:
        response=client.get('/desk/manager/discover')
        assert response.status_code==200 and response.json()['id']==identifier
        assert response.json()['status']=='complete'
