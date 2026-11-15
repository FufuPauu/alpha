from io import BytesIO
from pypdf import PdfReader
from data.drug_research import research_drug
from reports.drug_report import build_drug_report

def test_drug_dossier_keeps_identity_results_sources_and_gaps_separate(monkeypatch):
    class Response:
        def __init__(self,url,params):self.url=url;self.params=params
        def raise_for_status(self):pass
        def json(self):
            if 'clinicaltrials' in self.url:return {'studies':[{'hasResults':False,'protocolSection':{'identificationModule':{'nctId':'NCT00000001','briefTitle':'A placebo-controlled study'},'statusModule':{'overallStatus':'RECRUITING'},'designModule':{'phases':['PHASE2']}}}]}
            if 'pubchem' in self.url:return {'PropertyTable':{'Properties':[{'CID':123,'MolecularFormula':'C2H6'}]}}
            return {'results':[{'openfda':{'generic_name':['Test Drug']},'mechanism_of_action':['Experimental mechanism from label'],'set_id':'example'}]}
    monkeypatch.setattr('data.drug_research.requests.get',lambda url,params=None,timeout=None:Response(url,params))
    dossier=research_drug('Test Drug')
    assert dossier['studies'][0]['has_results'] is False
    assert len(dossier['sources'])==3 and 'patentes' in dossier['qualification']
    assert 'success_probability' not in dossier
    pdf=PdfReader(BytesIO(build_drug_report(dossier)))
    assert len(pdf.pages)>=2
    text=' '.join(p.extract_text() for p in pdf.pages)
    assert 'Test Drug' in text and 'Experimental mechanism' in text and 'NCT00000001' in text
