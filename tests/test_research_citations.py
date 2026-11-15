import pytest
from subjectivity.external_agent import JsonResearchAgent


def client(monkeypatch,response):
    monkeypatch.setenv('RESEARCH_AGENT_URL','https://model.example/research')
    class Reply:
        def raise_for_status(self):pass
        def json(self):return response
    monkeypatch.setattr('subjectivity.external_agent.requests.post',lambda *a,**k:Reply())
    return JsonResearchAgent()


def test_external_model_cannot_add_unsupplied_citations(monkeypatch):
    agent=client(monkeypatch,{'summary':'Claim','sources':['https://invented.example/claim']})
    with pytest.raises(ValueError,match='primary source'):agent.analyze('Review',{'source':'https://issuer.example/report'})


def test_citation_subset_is_not_presented_as_verified_factual_entailment(monkeypatch):
    source='https://issuer.example/report'
    agent=client(monkeypatch,{'summary':'Interpretation','sources':[source]})
    response=agent.analyze('Review',{'documents':[{'url':source,'text':'Reported material'}]})
    assert response['origin']=='EXTERNAL_MODEL_SOURCED_INTERPRETATION'
    assert 'remain unverified' in response['evidence_validation']


def test_sourceless_research_is_rejected_before_calling_the_model(monkeypatch):
    agent=client(monkeypatch,{})
    monkeypatch.setattr('subjectivity.external_agent.requests.post',lambda *a,**k:pytest.fail('No request without sources'))
    with pytest.raises(ValueError,match='source URLs'):agent.analyze('Review',{'facts':'A claim without a source'})
