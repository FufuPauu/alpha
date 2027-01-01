from datetime import datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from finding_alphas.db import Jsonb, now
from finding_alphas.jobs.worker import Worker
from finding_alphas.market_data.models import Quote
from finding_alphas.portfolio import scheduled_purchases, settlement
from test_rebuild_integration import services


def test_scheduled_purchase_is_delayed_idempotent_and_reuses_the_paper_book(services,monkeypatch):
    client,service = services
    clock = [now()]
    monkeypatch.setattr(scheduled_purchases,"now",lambda:clock[0])
    monkeypatch.setattr(settlement,"now",lambda:clock[0])
    madrid = ZoneInfo("Europe/Madrid")
    session = clock[0].astimezone(madrid).date()+timedelta(days=1)
    while session.weekday()>=5:
        session += timedelta(days=1)
    route = "/api/portfolio/scheduled-purchases"
    body = dict(symbol="G1A.DE",session_date=str(session),minimum_cents=60_000,
                maximum_cents=90_000,request_id=str(uuid4()))
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    inserted = client.post(route,json=body)
    assert inserted.status_code==202,inserted.text
    job = inserted.json()
    assert datetime.fromisoformat(job["due_at"]).astimezone(madrid)==datetime.combine(session,time(9,16),madrid)
    assert client.post(route,json=body).json()["id"]==job["id"]
    assert client.post(route,json=body|{"maximum_cents":80_000}).status_code==409
    assert service.queue.claim(["paper_buy"]) is None

    def quote_eur(symbol):
        zone = ZoneInfo("Europe/Berlin" if symbol.endswith(".DE") else "Europe/Madrid")
        quote = Quote(symbol,Decimal(70),"EUR",clock[0],"fixture","fixture","regularMarketPrice",clock[0],
                      True,datetime.combine(session,time(17,30),zone),datetime.combine(session,time(9),zone),zone.key)
        return quote,Decimal(1),dict(date=str(session),source="EUR",eur_per_unit="1"),True

    monkeypatch.setattr(service.ledger,"quote_eur",quote_eur)
    for symbol,isin,turnover in [("G1A.DE","DE0006602006",25_000_000),("NXT.MC","ES0126962069",378_000)]:
        analysis_id = uuid4()
        snapshot = dict(id=str(analysis_id),as_of=clock[0].isoformat(),symbol=symbol,isin=isin,sector="Industrials",
                        metrics=dict(daily_turnover_eur=turnover,market_cap_eur=11_000_000_000))
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                           (analysis_id,symbol,clock[0],Jsonb(snapshot)))
    blocked = client.post(route,json=body|{"symbol":"NXT.MC","request_id":str(uuid4())}).json()
    expiry = client.post(route,json=body|{"request_id":str(uuid4())}).json()
    service.db.execute("UPDATE job SET due_at=now()-interval '1 second' WHERE id=%s",(job["id"],))
    clock[0] = datetime.combine(session,time(9,30),madrid)
    worker = Worker(service)
    assert worker.run_once(kinds=["paper_buy"])
    result = client.get(f"/api/jobs/{job['id']}").json()["result"]
    assert result["status"]=="EXECUTED" and result["fill"]["quantity"]==12
    cost = result["fill"]["amount_cents"]
    assert 60_000<=cost<=90_000
    assert worker.handle(job|{"kind":"paper_buy","attempts":2})==result
    assert service.db.one("SELECT cash_cents FROM paper_account")["cash_cents"]==2_500_000-cost
    assert service.db.one("SELECT count(*) AS n FROM trade_journal")["n"]==1
    assert worker.handle(blocked|{"kind":"paper_buy","attempts":1})["reason"]=="PURCHASE_LIQUIDITY_UNVERIFIED"
    clock[0] = datetime.combine(session,time(17,30),madrid)
    assert worker.handle(expiry|{"kind":"paper_buy","attempts":1})["status"]=="EXPIRED"
    assert service.db.one("SELECT count(*) AS n FROM paper_event WHERE kind='BUY'")["n"]==1


def test_directed_target_completes_existing_lot_and_allows_a_new_thesis_to_exit(services,monkeypatch):
    client,service = services
    clock = [now()]
    monkeypatch.setattr(scheduled_purchases,"now",lambda:clock[0])
    monkeypatch.setattr(settlement,"now",lambda:clock[0])
    zone = ZoneInfo("Europe/Madrid")
    session = clock[0].astimezone(zone).date()+timedelta(days=1)
    while session.weekday()>=5:
        session += timedelta(days=1)
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    analysis_id = uuid4()
    analyzed_at = clock[0]
    snapshot = dict(id=str(analysis_id),as_of=analyzed_at.isoformat(),symbol="NXT.MC",
                    isin="ES0126962069",sector="Textiles",
                    metrics=dict(daily_turnover_eur=378_000,market_cap_eur=440_000_000))
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                       (analysis_id,"NXT.MC",analyzed_at,Jsonb(snapshot)))
    route = "/api/portfolio/scheduled-purchases"
    order = dict(symbol="NXT.MC",session_date=str(session))

    def submit(**fields):
        response = client.post(route,json=order|fields|dict(request_id=str(uuid4())))
        assert response.status_code==202,response.text
        return response.json()|{"kind":"paper_buy","attempts":1}

    small = submit(units=1,maximum_cents=200)
    target = submit(target_position=True,minimum_cents=199_850,maximum_cents=200_000)
    duplicate = submit(target_position=True,minimum_cents=199_850,maximum_cents=200_000)
    clock[0] = datetime.combine(session,time(9,30),zone)

    def quote_eur(symbol):
        quote = Quote(symbol,Decimal(".956"),"EUR",clock[0],"fixture","fixture","regularMarketPrice",
                      clock[0],True,datetime.combine(session,time(17,30),zone),
                      datetime.combine(session,time(9),zone),zone.key)
        return quote,Decimal(1),dict(date=str(session),source="EUR",eur_per_unit="1"),True

    monkeypatch.setattr(service.ledger,"quote_eur",quote_eur)
    worker = Worker(service)
    first = worker.handle(small)
    assert first["fill"]["quantity"]==1 and first["fill"]["amount_cents"]==146
    second = worker.handle(target)
    assert second["status"]=="EXECUTED" and second["fill"]["quantity"]>2000
    spent = first["fill"]["amount_cents"]+second["fill"]["amount_cents"]
    assert 199_850<=spent<=200_000
    assert worker.handle(target)==second
    assert worker.handle(duplicate)==dict(status="TARGET_REACHED",open_cost_cents=spent)
    position = client.get("/api/portfolio/positions/NXT.MC").json()["position"]
    assert position["directed_units"]==position["units"] and position["cost_cents"]==spent
    plan = dict(symbol="NXT.MC",current_units=position["units"],target_units=0,reasons=["THESIS_REVERSED"],
                thesis=dict(analysis_as_of=analyzed_at.isoformat()))
    with service.db.transaction() as conn:
        assert settlement.holding_sale_reason(conn,plan,clock[0])=="THESIS_REFRESH_REQUIRED"
        plan["thesis"]["analysis_as_of"] = (clock[0]+timedelta(hours=1)).isoformat()
        assert settlement.holding_sale_reason(conn,plan,clock[0]+timedelta(hours=1)) is None
