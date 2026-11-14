"""Audit coverage and legacy report labels must match actual export eligibility."""
from fastapi.testclient import TestClient
from api.app import create_app
from api import desktop
from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.pipeline import analyze


def test_audit_api_has_exactly_the_same_hundred_documented_risks():
    with TestClient(create_app()) as client:
        response=client.get('/desk/audit-checklist/summary')
        assert response.status_code==200
        audit=response.json()
        assert {r['number'] for r in audit['items']}==set(range(1,101))
        assert len(audit['items'])==sum(audit['counts'].values())==100
        document=client.get('/desk/audit-checklist')
        assert document.status_code==200
        assert 'attachment' in document.headers['content-disposition']
        for row in audit['items']:
            assert row['risk'] in document.text
            assert row['evidence'] and row['status'] in audit['counts']
        assert audit['items'][14]['status']=='CUBIERTO'  # Float32 failure was not reproduced.


def test_audit_integrity_failure_is_reported_instead_of_a_false_complete_catalogue(monkeypatch,tmp_path):
    monkeypatch.setattr(desktop,'ROOT',tmp_path)
    (tmp_path/'docs').mkdir()
    (tmp_path/'docs'/'AUDITORIA_100_PUNTOS.md').write_text('| 1 | Incomplete | CORREGIDO | Example |',encoding='utf-8')
    with TestClient(create_app()) as client:
        response=client.get('/desk/audit-checklist/summary')
        assert response.status_code==503
        assert 'integridad' in response.json()['detail']


def test_legacy_valuation_is_blocked_in_report_readiness_and_keeps_original_snapshot(monkeypatch,tmp_path):
    monkeypatch.setattr(desktop,'CACHE',tmp_path)
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    original=result['final']['target_price']
    result['layers']['2']['metrics']['scenarios']['base'].pop('terminal_fcff')
    identifier=desktop.persist(result,'equity')
    with TestClient(create_app()) as client:
        shown=client.get('/desk/analyses/'+identifier).json()
        assert shown['legacy_calculation']
        assert shown['report_readiness']['status']=='BLOCKED'
        assert shown['final']['target_price'] is None
        assert client.get('/desk/analyses/'+identifier+'/pdf').status_code==409
    assert desktop.captured(identifier,'equity')['result']['final']['target_price']==original
