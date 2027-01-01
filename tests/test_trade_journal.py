from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import smtplib
import json

import pytest
from finding_alphas.db import Jsonb,now
from finding_alphas.portfolio.journal import record_trade,backfill_journal,compare_execution,evaluate_trade_outcomes
from finding_alphas.portfolio.email_alerts import dispatch_email,message_for,public_settings,validate_settings
from test_rebuild_integration import services


def fill(db,key="fixture", *, stamp=None):
    at=stamp or now()
    p=dict(quantity=10,execution="AUTONOMOUS_PAPER",fill_eur="100.1",fees_cents=100,
        reasons=["ENTRY_THESIS_VALIDATED"],learning=dict(status="NO_VALIDATED_CALIBRATION",adjustment=0),
        thesis=dict(status="VALIDATED_QUANTITATIVE"))
    with db.transaction() as conn:
        conn.execute("INSERT INTO paper_event VALUES(%s,%s,'BUY','ABC',100200,%s)",(key,at,Jsonb(p)))
        return record_trade(conn,key)


def settings():return dict(enabled=True,host="smtp.example.com",port=465,username="owner@example.com",password="fixture-secret",sender="owner@example.com",recipient="owner@example.com")


def test_fill_journal_and_outbox_share_atomic_rollback_and_retry_idempotence(services):
    _,s=services
    with pytest.raises(ValueError):
        with s.db.transaction() as conn:
            conn.execute("INSERT INTO paper_event VALUES('rollback',now(),'BUY','ABC',100000,%s)",(Jsonb(dict(quantity=1)),))
            record_trade(conn,"rollback");raise ValueError("roll back the complete trade")
    assert not s.db.one("SELECT 1 FROM paper_event WHERE id='rollback'")
    assert not s.db.all("SELECT * FROM trade_notification")
    doc=fill(s.db)
    with s.db.transaction() as conn:record_trade(conn,"fixture")
    assert s.db.one("SELECT count(*) AS n FROM trade_journal")["n"]==1
    assert s.db.one("SELECT count(*) AS n FROM trade_notification")["n"]==2
    assert doc["learning_at_decision"]["adjustment"]==0 and "cumple" in doc["reasons"][0]


def test_reconstruction_never_rewrites_original_events_or_sends_old_trade_emails(services):
    client,s=services
    s.db.execute("INSERT INTO paper_event VALUES('legacy',now(),'SELL','ABC',1000,%s)",(Jsonb(dict(quantity=1)),))
    original=s.db.one("SELECT * FROM paper_event WHERE id='legacy'")
    assert backfill_journal(s.db)==1 and backfill_journal(s.db)==0
    assert s.db.one("SELECT * FROM paper_event WHERE id='legacy'")==original
    assert not s.db.all("SELECT * FROM trade_notification")
    response=client.get("/api/portfolio/trade-journal").json()["trades"][0]
    assert response["integrity_verified"] and response["document"]["provenance"]=="RECONSTRUCTED_FROM_ORIGINAL_RECORDS"
    assert "no guardó" in response["document"]["reasons"][0]


def test_email_settings_are_not_a_claim_of_delivery_and_never_expose_password():
    s=settings();public=public_settings(s)
    assert "password" not in public and public["password_configured"]
    invalid=s|dict(recipient="owner@example.com\nBcc:someone@example.com")
    with pytest.raises(ValueError):validate_settings(invalid)
    with pytest.raises(ValueError):validate_settings(s|dict(port=25))


def test_journal_detects_a_changed_source_event_instead_of_silently_reinterpreting_it(services):
    client,s=services;fill(s.db)
    s.db.execute("UPDATE paper_event SET payload=payload||%s::jsonb WHERE id='fixture'",(Jsonb(dict(quantity=99)),))
    row=client.get("/api/portfolio/trade-journal").json()["trades"][0]
    assert not row["integrity_verified"] and row["document"]["quantity"]==10


def test_email_claim_is_unique_and_unknown_delivery_is_not_blindly_resent(services):
    _,s=services;fill(s.db)
    calls=[]
    def accepted(document,configuration):calls.append(document["event_id"]);return dict(smtp_accepted=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:dispatch_email(s.db,sender=accepted,settings=settings()),range(2)))
    assert calls==["fixture"] and sum(r["sent"] for r in results)==1
    assert s.db.one("SELECT state,receipt FROM trade_notification WHERE channel='EMAIL'")["receipt"]["smtp_accepted"]
    fill(s.db,"uncertain")
    def uncertain(*args):raise TimeoutError("do not publish transport details")
    assert dispatch_email(s.db,sender=uncertain,settings=settings())["status"]=="UNKNOWN"
    dispatch_email(s.db,sender=accepted,settings=settings())
    assert calls==["fixture"]


def test_smtp_authorization_failure_is_visible_without_leaking_credentials(services):
    client,s=services;fill(s.db)
    def rejected(*args):raise smtplib.SMTPAuthenticationError(535,b"sensitive transport response")
    assert dispatch_email(s.db,sender=rejected,settings=settings())["status"]=="FAILED"
    row=s.db.one("SELECT error_code FROM trade_notification WHERE channel='EMAIL'")
    assert row["error_code"]=="SMTP_AUTHORIZATION_FAILED"
    invalid=settings()|dict(password="sensitive"*100)
    response=client.post("/api/portfolio/email-notifications",json=invalid)
    assert response.status_code==422 and "sensitive" not in response.text


def test_in_app_read_receipts_are_independent_of_email_and_message_explains_paper_mode(services):
    client,s=services;doc=fill(s.db)
    inbox=client.get("/api/portfolio/notifications").json()
    assert inbox["unread"]==1
    client.post("/api/portfolio/notifications/read",json=dict(ids=[inbox["notifications"][0]["id"]]))
    assert client.get("/api/portfolio/notifications").json()["unread"]==0
    assert s.db.one("SELECT state FROM trade_notification WHERE channel='EMAIL'")["state"]=="WAITING_CONFIG"
    msg=message_for(doc,settings())
    body=msg.get_body(preferencelist=('plain',)).get_content()
    assert "simulación" in msg["Subject"] and "cumple" in body
    assert "fixture-secret" not in msg.as_string() and "NO_VALIDATED_CALIBRATION" in body
    assert next(msg.iter_attachments()).get_content_type()=="application/pdf"


def test_trade_followup_cannot_claim_immediate_learning_or_apply_a_model(services):
    _,s=services;stamp=now()-timedelta(days=100);fill(s.db,stamp=stamp)
    dates=[(stamp+timedelta(days=i)).date().isoformat() for i in range(80)]
    prices={d:100*1.001**i for i,d in enumerate(dates)}
    s.db.execute("INSERT INTO evaluation_capture VALUES('fixture','ABC',now(),%s)",(Jsonb(dict(base_currency="EUR",prices=prices)),))
    s.db.execute("INSERT INTO app_config(key,value) VALUES('world_benchmark:daily-v2:fixture',%s)",(Jsonb(dict(prices={d:100*1.0005**i for i,d in enumerate(dates)},metadata=dict(currency="EUR"))),))
    result=evaluate_trade_outcomes(s.db,as_of=now()+timedelta(seconds=1))
    assert result["new_outcomes"]==2
    outcomes=s.db.all("SELECT document FROM trade_outcome")
    assert all(not r["document"]["feeds_calibration_directly"] for r in outcomes)
    assert all(r["document"]["active_return"]>0 for r in outcomes)
    assert evaluate_trade_outcomes(s.db,as_of=now()+timedelta(seconds=1))["new_outcomes"]==0


def test_sale_followup_compares_the_replacement_and_cash_with_holding():
    sale=dict(side="SELL",amount_cents=9980,decision_market_cents=10_000,tax_reserve_cents=100)
    plain=compare_execution(sale,.10)
    assert plain["comparison"]=="SELL_TO_CASH_VS_HOLD" and plain["advantage_cents"]==-1120
    linked=compare_execution(sale,.10,reinvestment=dict(symbol="NEW",cost_cents=8000,terminal_cents=9200))
    assert linked["comparison"]=="LINKED_ROTATION_VS_HOLD" and linked["advantage_cents"]==80
