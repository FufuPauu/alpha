"""Evidence, economic action and executed-experience boundaries."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pypdf import PdfReader

from finding_alphas.db import Jsonb,now
from finding_alphas.portfolio.decision_labels import transaction_action
from finding_alphas.portfolio.experience import SALE_SCOPES,SCOPE,apply_experience,lineage,refresh_trade_learning,sale_feedback
from finding_alphas.portfolio.journal import record_trade,report_document
from finding_alphas.portfolio.learning import train_calibration
from finding_alphas.research.memorandum import investment_memo, thesis_evidence
from finding_alphas.research.primary_evidence import collect_primary_evidence,extract_document,public_issuer_host
from test_adaptive_manager import cohort,signal
from test_rebuild_integration import services,sample


@pytest.mark.parametrize("side,payload,expected",[
    ("BUY",{},"BUY"),("BUY",{"purchase_opportunity":{"mode":"REENTRY"}},"REBUY"),
    ("BUY",{"purchase_opportunity":{"mode":"DIP_ADD"}},"DIP_ADD"),
    ("BUY",{"action":"OVERWEIGHT"},"ADD"),("SELL",{"action":"TRIM"},"TRIM"),
    ("SELL",{"reasons":["RECOVER_DEPLOYED_CAPITAL"]},"FREE_CALL"),("SELL",{},"SELL")])
def test_economic_action_never_changes_ledger_side(side,payload,expected):
    result=transaction_action(payload,side)
    assert result["code"]==expected and result["ledger_side"]==side


def test_memo_turns_missing_evidence_into_tasks_without_treating_homepage_as_a_filing():
    snapshot=sample(uuid4());snapshot["metrics"]["fcf_conversion"]=None
    snapshot["primary_evidence"]={"documents":[{"source_kind":"ISSUER_SITE","financial_disclosure":False}]}
    before=deepcopy(snapshot);memo=investment_memo(snapshot,{})
    requests={r["code"]:r for r in memo["data_requests"]}
    assert requests["MIN_FCF_CONVERSION"]["blocks"] and "PRIMARY_DISCLOSURES" in requests
    assert not memo["capital_decision"].get("order") and memo["disconfirmers"]
    assert "no es una rentabilidad" in memo["limitations"][1] and snapshot==before


def test_decision_reprices_frozen_scenarios_in_quote_currency():
    snapshot = dict(reporting_currency="USD",quote={"currency":"GBp","price":"800"},
                    valuation={"assumptions":{"comparison_price":10},
                               "scenarios":{"bear":{"price":9},"base":{"price":12}}},
                    investment_memo={"data_requests":[{"code":"DEBT","blocks":True}]})
    before = deepcopy(snapshot)
    evidence = thesis_evidence(snapshot,"900")
    assert evidence["currency"] == "GBp" and evidence["reviewed_price"] == 900
    bear,base = evidence["scenarios"]
    assert bear["value_per_share"] == 720 and bear["gap_to_price"] == pytest.approx(-.20)
    assert base["value_per_share"] == 960 and base["gap_to_price"] == pytest.approx(960/900-1)
    assert evidence["data_requests"][0]["blocks"] and snapshot == before
    del snapshot["valuation"]["assumptions"]["comparison_price"]
    assert not thesis_evidence(snapshot,"900")["scenarios"]


def test_document_extraction_discards_navigation_and_bounds_quotes():
    body=("<html><nav>tariff refinancing competition</nav><script>cash flow</script>"
          "<main>Financial statements. Balance sheets. Cash flows. Inventory rose while receivables grew. "
          +"Document discussion. "*250+"</main><footer>dilution</footer></html>").encode()
    doc,_=extract_document(body,"https://issuer.example/annual-report",published_on=None,retrieved_at=now())
    assert set(doc["topic_mentions"])=={"CASH_QUALITY"}
    assert len(doc["excerpt"].split())<=22 and doc["financial_sections_detected"]==3
    assert not any(k in doc for k in ("text","raw_text","body"))


def test_pdf_reader_samples_notes_within_a_fixed_page_budget():
    from reportlab.pdfgen.canvas import Canvas
    buffer=BytesIO();canvas=Canvas(buffer)
    for i in range(45):
        canvas.drawString(40,760,"Financial statements and cash flows. Page "+str(i+1))
        canvas.showPage()
    canvas.save()
    doc,_=extract_document(buffer.getvalue(),"https://issuer.example/annual.pdf",published_on=None,retrieved_at=now())
    assert len(doc["pages_read"])==30 and doc["pages_read"][:10]==list(range(1,11))
    assert doc["pages_read"][-1]==45 and doc["extraction_scope"]=="SELECTED_30_PAGES_MAX"


def test_issuer_origin_cannot_access_local_addresses_or_another_company(monkeypatch):
    import finding_alphas.research.primary_evidence as primary
    monkeypatch.setattr(primary.socket,"getaddrinfo",lambda *a,**k:[(0,0,0,"",("127.0.0.1",443))])
    with pytest.raises(ValueError):public_issuer_host("https://issuer.example/report","https://issuer.example")
    with pytest.raises(ValueError):public_issuer_host("https://other.example/report","https://issuer.example")
    monkeypatch.setattr(primary.socket,"getaddrinfo",lambda *a,**k:[(0,0,0,"",("8.8.8.8",443))])
    assert public_issuer_host("https://ir.issuer.example/report","https://www.issuer.example")=="ir.issuer.example"


def test_primary_collection_is_bounded_and_archived_separately_from_analysis(services,monkeypatch):
    import finding_alphas.research.primary_evidence as primary
    _,s=services;snapshot=sample(uuid4())
    snapshot.update(company={"website":"https://issuer.example"},filings=[
        {"url":"https://www.sec.gov/Archives/edgar/data/123/annual.htm","date":"2026-01-01"}])
    calls=[]
    monkeypatch.setattr(primary,"public_issuer_host",lambda *args:"issuer.example")
    def get(provider,url,**kwargs):
        calls.append(url)
        if provider=="sec_directory":raise ValueError("source unavailable")
        return SimpleNamespace(body=("<main>Company operations "*80+"</main><a href='/annual-report'>Annual report</a>").encode(),retrieved_at=now())
    before=deepcopy(snapshot)
    report=collect_primary_evidence(s.db,SimpleNamespace(get=get),snapshot,budget=2)
    assert len(calls)==2 and report["failures"] and len(report["documents"])==1
    assert not report["documents"][0]["financial_disclosure"] and snapshot==before
    assert s.db.one("SELECT value FROM app_config WHERE key='company_evidence:ABC'")["value"]==report
    assert not s.db.all("SELECT id FROM analysis")


@pytest.mark.parametrize("direction",[-1,1])
def test_executed_experience_has_its_own_cohort_and_combined_adjustment_cap(direction):
    cutoff=datetime(2025,6,1,tzinfo=timezone.utc);snapshot=sample(uuid4())
    origin=lineage(snapshot,{})
    c=cohort(direction);c.update({k:origin[k] for k in ("model_version","policy_version","signal_version","filters_hash")})
    bundle=train_calibration({"cohorts":[c]},as_of=cutoff)|{"source":SCOPE}
    assert bundle["models"]
    opinion=signal();opinion["learning"]={"adjustment":direction*.023}
    before=deepcopy(opinion)
    adjusted=apply_experience(opinion,snapshot,{},bundle,clock=cutoff)
    delta=adjusted["score"]-opinion["score"]
    assert 0<direction*delta<=.002+1e-12
    assert abs(delta+opinion["learning"]["adjustment"])<=.025+1e-12
    assert opinion==before and adjusted["trade_learning"]["input_signal"]["score"]==opinion["score"]
    assert apply_experience(opinion,snapshot,{"changed":True},bundle,clock=cutoff)["score"]==opinion["score"]
    assert apply_experience(opinion,snapshot,{},bundle|{"source":"RESEARCH"},clock=cutoff)["score"]==opinion["score"]


def test_old_fills_do_not_turn_into_calibration_without_frozen_lineage(services):
    from test_trade_journal import fill
    _,s=services;fill(s.db,stamp=now()-timedelta(days=100))
    outcome=dict(entry="2024-01-01",exit="2024-04-01",gross_total_return=.1,benchmark_return=.05)
    s.db.execute("INSERT INTO trade_outcome(event_id,horizon,version,document,observed_at) VALUES('fixture',63,'trade-followup-2',%s,%s)",(Jsonb(outcome),now()-timedelta(seconds=1)))
    bundle=refresh_trade_learning(s.db)
    assert not bundle["models"] and bundle["input_trades"]==1
    assert bundle["skipped"]=={"UNFROZEN_EXPERIENCE_LINEAGE":1}


@pytest.mark.parametrize("direction",[-1,1])
def test_sale_feedback_can_only_raise_the_discretionary_hurdle(direction):
    cutoff=datetime(2025,6,1,tzinfo=timezone.utc)
    snapshot=sample(uuid4())
    origin=lineage(snapshot,{},SALE_SCOPES["ROTATE"])
    group=cohort(direction)
    group.update({k:origin[k] for k in ("model_version","policy_version","signal_version","filters_hash")})
    bundle=train_calibration({"cohorts":[group]},as_of=cutoff)
    result=sale_feedback(snapshot,signal(),{},bundle,"ROTATE",clock=cutoff)
    assert result["status"]=="APPLIED"
    if direction<0:
        assert 0<result["additional_hurdle"]<=.01
    else:
        assert result["additional_hurdle"]==0
    assert sale_feedback(snapshot,signal(),{},bundle,"CASH",clock=cutoff)["additional_hurdle"]==0


def test_report_uses_only_original_executed_decision_and_does_not_rewrite_journal(services):
    client,s=services;identifier=uuid4();run=uuid4();snap=sample(identifier);event=f"MANAGED:{run}:ABC"
    s.db.execute("INSERT INTO analysis VALUES(%s,'ABC',now(),%s,'fixture',now())",(identifier,Jsonb(snap)))
    s.db.execute("INSERT INTO manager_run(id,summary) VALUES(%s,'{}')",(run,))
    original=dict(analysis_id=str(identifier),current_units=12,target_units=4,current_weight=.12,target_weight=.04,metrics={})
    s.db.execute("INSERT INTO manager_decision VALUES(%s,'ABC',%s,'FREE_CALL','EXECUTED',%s)",(run,identifier,Jsonb(original)))
    with s.db.transaction() as conn:
        conn.execute("INSERT INTO paper_event VALUES(%s,now(),'SELL','ABC',80000,%s)",(event,Jsonb(dict(analysis_id=str(identifier),quantity=8,reasons=["RECOVER_DEPLOYED_CAPITAL"]))))
        record_trade(conn,event,notify=False)
    before=s.db.one("SELECT * FROM trade_journal WHERE event_id=%s",(event,))
    doc=report_document(s.db,event)
    assert doc["decision_context"]["target_units"]==4 and doc["presentation_supplement"]
    response=client.get("/api/portfolio/trade-journal/report",params={"event_id":event})
    assert response.status_code==200 and response.content.startswith(b"%PDF")
    text=" ".join(p.extract_text() for p in PdfReader(BytesIO(response.content)).pages)
    assert "free call" in text and "expuesta a pérdidas" in text and "decisión original" in text
    assert s.db.one("SELECT * FROM trade_journal WHERE event_id=%s",(event,))==before
    assert s.db.one("SELECT count(*) AS n FROM paper_event")["n"]==1


def test_fill_freezes_the_numeric_case_and_changed_source_cannot_change_the_report(services):
    _,s=services;snapshot=sample(uuid4());identifier=snapshot["id"]
    snapshot["valuation"].update(price=75,upside=.5)
    s.db.execute("INSERT INTO analysis VALUES(%s,'ABC',%s,%s,'fixture',now())",(identifier,now()-timedelta(seconds=1),Jsonb(snapshot)))
    with s.db.transaction() as conn:
        conn.execute("INSERT INTO paper_event VALUES('case',now(),'BUY','ABC',10000,%s)",(Jsonb(dict(analysis_id=identifier,quantity=1,reasons=["ENTRY_THESIS_VALIDATED"])),))
        frozen=record_trade(conn,"case",notify=False)
    assert frozen["investment_case"]["valuation"]["price"]==75
    assert frozen["investment_case"]["metrics"]["margin_of_safety"]==.34
    s.db.execute("UPDATE paper_event SET payload=payload||%s WHERE id='case'",(Jsonb(dict(quantity=999)),))
    presented=report_document(s.db,"case")
    assert presented["presentation_warning"] and presented["quantity"]==1
    assert presented["investment_case"]==frozen["investment_case"]
