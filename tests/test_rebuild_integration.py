from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from finding_alphas.api.app import build_app
from finding_alphas.config import Settings
from finding_alphas.db import Jsonb, now, upsert_instruments
from finding_alphas.jobs.queue import Queue
from finding_alphas.jobs.worker import Worker
from finding_alphas.adapters.http import SourceError
from finding_alphas.market_data.models import Quote
from finding_alphas.market_data.universe import Universe
from finding_alphas.portfolio.capital import position_capital
from finding_alphas.portfolio.ledger import PaperLedger
from finding_alphas.portfolio.manager import PortfolioManager, make_plan, size_target
from finding_alphas.portfolio.marks import nav_document, portfolio_nav
from finding_alphas.portfolio.policy import evaluate
from finding_alphas.portfolio.settlement import commit_cycle, order_quote_reason


@pytest.fixture
def services(tmp_path):
    """Legacy execution/market simulations use only injected inputs."""
    yield from _services(tmp_path, offline_replay=True)


@pytest.fixture
def hub_services(tmp_path):
    """Use the exact source and execution policy of the desktop app."""
    yield from _services(tmp_path, offline_replay=False)


def _services(tmp_path, *, offline_replay):
    dsn = os.getenv("ALPHAS_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Se requiere PostgreSQL de pruebas.")
    from psycopg.conninfo import conninfo_to_dict
    assert conninfo_to_dict(dsn)["dbname"].endswith("_test")
    settings = replace(Settings(),dsn=dsn,storage=tmp_path,launch_authority=True,offline_replay=offline_replay)
    app = build_app(settings)
    with TestClient(app) as client:
        db = app.state.services.db
        db.execute("""
            TRUNCATE hub_document,trade_outcome,trade_notification,trade_journal,paper_decision,paper_event,paper_lot,paper_mark,paper_account,analysis,job,catalog_quote,instrument,
                     app_config,source_health,source_response,source_cursor,legacy_analysis,
                     manager_decision,manager_run,paper_nav,evaluation_capture
        """)
        yield client,app.state.services


def test_migrate_reconciles_a_historical_book_without_duplicating_it(services,tmp_path):
    import json
    import sqlite3

    from finding_alphas.migration import migrate

    _,service=services
    root=tmp_path/"legacy-source"
    path=root/".cache"/"manager"/"paper.sqlite"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as legacy:
        legacy.executescript("""
            CREATE TABLE meta(key TEXT, value TEXT);
            CREATE TABLE events(id TEXT, at TEXT, kind TEXT, payload TEXT);
            CREATE TABLE lots(id INTEGER,ticker TEXT,remaining INTEGER,cost INTEGER,region TEXT,style TEXT,analysis TEXT);
            INSERT INTO meta VALUES('cash','2479900');
            INSERT INTO lots VALUES(1,'ABC',2,20100,'USA','VALUE','legacy-analysis');
        """)
        legacy.execute("INSERT INTO events VALUES('buy-1','2024-01-01T00:00:00+00:00','BUY',?)",(
            json.dumps(dict(ticker="ABC",price_eur_exact="100",quantity=2,fees_cents=100)),))
    first=migrate(service.db,root)
    assert migrate(service.db,root)==first
    assert (first["cash_cents"],first["cost"],first["events"],first["lots"])==(2479900,20100,1,1)
    account=service.db.one("SELECT * FROM paper_account WHERE id=1")
    assert not account["write_authority"] and not account["enabled"]
    nav=portfolio_nav(service.db)
    assert nav["reconciliation"]["buy_debits_cents"]==20100
    assert nav["reconciliation"]["recorded_fees_cents"]==100
    assert nav["reconciliation"]["cash_difference_cents"]==0


def test_paper_nav_reconciles_cash_and_profit_without_counting_pending_dividends_as_cash(services):
    _,service=services
    db=service.db
    db.execute("INSERT INTO paper_account VALUES(1,10000,9700,141,false,false,NULL,false)")
    for key,kind,amount,payload in [
        ("a","BUY",2000,{"fees_cents":50}),
        ("b","SELL",1170,{"realized_pnl_cents":170,"fees_cents":50}),
        ("c","SELL",480,{"realized_pnl_cents":-520,"fees_cents":50}),
        ("d","DIVIDEND_ACCRUAL",50,{}),
        ("e","DIVIDEND_ACCRUAL",790,{}),
        ("PAY:d","DIVIDEND",50,{}),
    ]:
        db.execute("INSERT INTO paper_event VALUES(%s,now(),%s,'A',%s,%s)",(key,kind,amount,Jsonb(payload)))
    nav=portfolio_nav(db)
    assert nav["cash_cents"]==9700 and nav["available_cents"]==9559
    assert nav["realized_cents"]==-350 and nav["dividend_receivables_cents"]==790
    assert nav["net_result_cents"]==349
    assert nav["reconciliation"]==dict(
        buy_debits_cents=2000,sell_credits_cents=1650,paid_dividends_cents=50,recorded_fees_cents=150,
        realized_gains_cents=170,realized_losses_cents=-520,sales_without_pnl=0,
        movements_without_cash=0,cash_difference_cents=0,pnl_difference_cents=0)


def test_mark_rounds_once_per_listing():
    stamp=now()
    account=dict(initial_cents=200,cash_cents=0,reserve_cents=0)
    lot=dict(symbol="A",units=1,cost_cents=100,mark=dict(unit_eur="1.005",status="OBSERVED",
            quote=dict(observed_at=stamp.isoformat())))
    nav=nav_document(account,[lot,lot.copy()],stamp)
    assert nav["observed_holdings_cents"]==201
    assert nav["unrealized_cents"]==1


def test_liquidity_averages_turnover_of_each_session_and_rejects_missing_inputs():
    from finding_alphas.portfolio.liquidity import daily_liquidity,purchase_capacity_cents
    closes=[2000]*10+[1000]*10
    volumes=[1000]*10+[10000]*10
    assert daily_liquidity(closes,volumes,eur_per_price_unit=.011)==(5500,66000)
    assert daily_liquidity(closes,[*volumes[:-1],None],eur_per_price_unit=.011)==(None,None)
    assert daily_liquidity(closes,volumes,eur_per_price_unit=None)==(5500,None)
    assert purchase_capacity_cents({"metrics":{"daily_turnover_eur":"500000.99"}})==500000


def test_queue_reclamation_retries_and_fencing(services):
    _, service = services
    queue = Queue(service.db)
    queued = queue.enqueue("research",{"symbol":"AAPL"},"same")
    assert queue.enqueue("research",{"symbol":"AAPL"},"same")["id"]==queued["id"]
    leased = queue.claim()
    assert leased["attempts"]==1
    service.db.execute("UPDATE job SET lease_until=now()-interval '1 second'")
    assert queue.renew(leased)==0
    assert queue.finish(leased,{"late":True})==0
    assert queue.fail(leased,"late")==0
    resumed = queue.claim()
    assert resumed["id"]==leased["id"] and resumed["attempts"]==2
    assert queue.renew(leased)==0
    assert queue.renew(resumed)==1
    assert queue.finish(leased,{})==0
    queue.fail(resumed,"Temporal",15)
    assert queue.claim() is None
    service.db.execute("UPDATE job SET due_at=now()")
    new_lease = queue.claim()
    assert new_lease["attempts"]==3 and queue.finish(new_lease,{"finished":True})==1


def test_search_by_name_symbol_country_and_activity(services):
    client, service = services
    with service.db.transaction() as conn:
        upsert_instruments(conn,[dict(symbol="XXXX.MC",name="Compañía de Pruebas",currency="EUR",
                                   exchange="XMAD",country="ES",source_url="https://mcp.financial-hub.es/mcp",observed_at=now(),
                                     isin="ES0000000012")])
    for term in ["compania","XXXX.MC","ES0000000012"]:
        response = client.get("/api/instruments",params={"q":term,"country":"ES"})
        assert response.status_code==200 and response.json()["items"][0]["symbol"]=="XXXX.MC"
    assert client.get("/api/activity").status_code==200
    assert client.get("/api/markets").json()[0]["country"]=="ES"
    assert client.post("/api/research",json={"symbol":"X"},headers={"origin":"https://external.invalid"}).status_code==403
    assert client.post("/api/backtest",json={"symbols":["AAPL"],"top_n":2}).status_code==422


def sample(identifier):
    from finding_alphas.research.service import RESEARCH_VERSION
    stamp = now()
    return dict(id=str(identifier),symbol="ABC",country="US",cik=123,as_of=stamp.isoformat(),version=RESEARCH_VERSION,
                quote={"price":"51.34","currency":"EUR"},fx={"eur_per_unit":"1"},
                controls=dict(balance="PASS",coverage=.9,fiscal_age_days=90,working_capital_observed=True,
                              conflicting_fields=[],share_basis="ACCIONES ACTUALES",sector_identified=True),
                valuation=dict(status="COMPLETE",upside=.5,uncertainty={"rejected":.001,"below_market":.15,
                                                                       "median_dispersion":.01}),
                risks={"status":"COMPLETE"},metrics=dict(market_cap_eur=1e9,roiic_5y=.2,fcf_conversion=2.1,
                                                        cfo_margin=.2,operating_margin=.23,price_earnings=4,margin_of_safety=.34,
                                                        daily_turnover_eur=10_000_000))


def test_policy_separates_missing_and_below_threshold():
    company = sample(uuid4())
    company["metrics"].update(roiic_5y=.01,fcf_conversion=None)
    result = evaluate(company,{})
    value = next(s for s in result["strategies"] if s["strategy"]=="VALUE")
    reasons = {row["code"]:row["state"] for row in value["reasons"]}
    assert reasons["MIN_ROIIC_5Y"]=="FAIL"
    assert reasons["MIN_FCF_CONVERSION"]=="MISSING"


class Prices:
    def quote(self,symbol):
        stamp = now()
        return Quote(symbol,Decimal("51.34"),"EUR",stamp,"source","fixture","observed",stamp,True,stamp+timedelta(hours=1))

    def fx(self,currency,day):
        return Decimal(1),day,"EUR"


class IntermittentPrices(Prices):
    broken = True

    def quote(self,symbol):
        if self.broken:
            self.broken = False
            raise SourceError("fixture","proveedor intermitente",retry_after=15)
        return super().quote(symbol)


@pytest.mark.parametrize("strategy",["VALUE","SMALL_MID","LARGE_DIP"])
def test_dispatch_research_to_actual_paper_fill(services,monkeypatch,strategy):
    _, service = services
    db = service.db
    db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL)")
    service.ledger = PaperLedger(db,IntermittentPrices())
    def observe(identifier,symbol,parameters):
        snapshot = sample(identifier)
        snapshot["metrics"].update(free_cash_flow=100_000_000,daily_turnover_eur=8_000_000,
                                   margin_of_safety=.34 if strategy=="VALUE" else .2,
                                   market_cap_eur=20e9 if strategy=="LARGE_DIP" else 900e6)
        snapshot["signals"]={"peak_to_last":.25}
        db.execute("INSERT INTO analysis VALUES(%s,%s,now(),%s,'test',now())",
                   (identifier,symbol,Jsonb(snapshot)))
        return snapshot|{"status":"COMPLETE"}
    monkeypatch.setattr(service.research,"analyze",observe)
    job = service.queue.enqueue("research",{"symbol":"ABC","automatic":True})
    worker = Worker(service)
    assert worker.run_once()
    assert service.queue.get(job["id"])["state"]=="DONE"
    assert worker.run_once()
    assert db.one("SELECT state FROM job WHERE kind='paper'")["state"]=="RETRY"
    assert service.ledger.state()["events"]==[]
    db.execute("UPDATE job SET due_at=now() WHERE kind='paper'")
    assert worker.run_once()
    state = service.ledger.state()
    assert state["events"][0]["kind"]=="BUY"
    assert state["events"][0]["payload"]["strategy"]==strategy
    assert state["account"]["cash_cents"]==2500000-state["events"][0]["amount_cents"]
    assert state["events"][0]["payload"]["fees_cents"]>0


def test_concurrent_retry_fills_exactly_once(services):
    _, service = services
    db = service.db
    db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL)")
    identifier = uuid4()
    snapshot = sample(identifier)
    db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,'ABC',%s,%s,'test')",
               (identifier,datetime.fromisoformat(snapshot["as_of"]),Jsonb(snapshot)))
    ledger = PaperLedger(db,Prices())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _:ledger.execute(snapshot),range(6)))
    assert [res["status"] for res in results]==["BUY"]*6
    state = ledger.state()
    assert len(state["events"])==len(state["lots"])==1
    assert state["lots"][0]["units"]==11
    assert state["account"]["cash_cents"]==2500000-state["events"][0]["amount_cents"]
    assert state["events"][0]["payload"]["fees_cents"]>0


def test_managed_minimum_rounds_up_using_execution_fx(services):
    client, service = services
    db = service.db
    db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    identifier = uuid4()
    snapshot = sample(identifier)
    clock = now()
    snapshot["quote"] = {"price":"163.75","currency":"USD"}
    snapshot["fx"] = {"eur_per_unit":"0.8"}
    quote = Quote("ABC",Decimal("163.75"),"USD",clock,"source","fixture","observed",clock,
                  True,clock+timedelta(hours=1))
    db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,'ABC',%s,%s,'test')",
               (identifier,clock,Jsonb(snapshot)))
    mark = dict(status="OBSERVED",quote=quote.document(),unit_eur="131",
                fx=dict(eur_per_unit="0.8",date=clock.date().isoformat(),source="fixture"))
    plan = make_plan("ABC",snapshot,0,mark=mark,region="USA",style="VALUE",issuer="CIK:123",
                     current_weight=0,current_cost_cents=0)
    size_target(plan,.022,2_500_000)
    assert plan["action"]=="BUY" and plan["target_units"]==5
    commit_cycle(db,uuid4(),{"capital_cents":2_500_000},[plan])
    execution = plan["execution"]
    assert execution["quantity"]==5
    assert execution["gross_cents"]==65_566  # 5 × EUR 131 plus 10 bps, rounded to cents.
    assert plan["purchase_preview"]["total_cents"]==execution["amount_cents"]
    position = client.get("/api/portfolio/positions/ABC").json()["position"]
    assert position["quote"]["currency"]=="USD" and position["value_cents"]==65_500


def test_candidate_keeps_research_thesis_when_execution_quote_is_unavailable(services,monkeypatch):
    client, service = services
    db = service.db
    db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    identifier = uuid4()
    snapshot = sample(identifier) | {"name":"Empresa de prueba","status":"COMPLETE","history_ref":"fixture"}
    snapshot["risks"]["annualized_volatility"] = .16
    db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,'ABC',%s,%s,'test')",
               (identifier,datetime.fromisoformat(snapshot["as_of"]),Jsonb(snapshot)))

    def unavailable(symbol):
        raise SourceError("fixture","cotización no disponible")

    monkeypatch.setattr(service.manager,"mark",unavailable)
    run = uuid4()
    service.manager.cycle(run)
    view = client.get("/api/portfolio/manager").json()
    decision, = view["decisions"]
    assert view["current"]["id"]==str(run)
    assert decision["action"]=="WAIT" and decision["status"]=="OBSERVED"
    document = decision["document"]
    assert document["name"]=="Empresa de prueba"
    assert document["reasons"][0]=="MARKET_DATA_UNAVAILABLE"
    assert document["thesis"]["status"]=="VALIDATED_QUANTITATIVE"
    assert any(check["code"]=="MIN_MARGIN_OF_SAFETY" for check in document["thesis"]["checks"])
    assert not db.one("SELECT 1 FROM paper_event")


def test_manager_exposes_pending_execution_and_sales_independently_of_recent_movements(services):
    client, service = services
    db = service.db
    sale = service.queue.enqueue("sell",{"symbol":"ABC","units":4},"pending-sale",priority=15)
    review = service.queue.enqueue("manage",{},"pending-review",priority=14)
    completed = service.queue.enqueue("mark",{},"completed-mark")
    service.queue.enqueue("research",{"symbol":"OTHER"},"unrelated-research")
    db.execute("UPDATE job SET state='DONE' WHERE id=%s",(completed["id"],))
    db.execute("INSERT INTO paper_event VALUES('old-sale',now()-interval '1 day','SELL','ABC',1500,%s)",
               (Jsonb({"quantity":4,"realized_pnl_cents":100}),))
    for index in range(51):
        db.execute("INSERT INTO paper_event VALUES(%s,now(),'BUY','XYZ',1000,%s)",
                   (f"buy-{index}",Jsonb({"quantity":1})))
    response = client.get("/api/portfolio/manager")
    assert response.status_code==200
    view = response.json()
    assert [row["id"] for row in view["jobs"]]==[str(sale["id"]),str(review["id"])]
    assert view["jobs"][0]["symbol"]=="ABC" and view["jobs"][0]["units"]=="4"
    assert [row["id"] for row in view["sales"]]==["old-sale"]
    assert view["sales"][0]["payload"]["quantity"]==4
    assert view["at"]


def test_screen_summaries_keep_positions_and_defer_expensive_sections(services):
    from finding_alphas.reporting.screen_metrics import MARKET_DEPTH_KEY, EVALUATION_KEY, refresh_screen_metrics

    client, service = services
    db = service.db
    run = uuid4()
    db.execute("INSERT INTO manager_run(id,summary) VALUES(%s,%s)",(run,Jsonb(dict(
        candidate_reviews=19, eligible_candidates=2, optimizer={"raw_scenarios":[1,2]}, portfolio_guard={"risk_stop":True}))))
    db.execute("INSERT INTO manager_decision VALUES(%s,'ABC',NULL,'BUY','DEFERRED',%s)",
               (run,Jsonb(dict(reasons=["QUOTE_EXPIRED"],capital_cents=10000))))
    summary = client.get("/api/portfolio/manager?compact=true").json()
    complete = client.get("/api/portfolio/manager").json()
    assert summary["positions"]==complete["positions"] and summary["nav"]==complete["nav"]
    assert summary["deferred_count"]==1 and summary["deferred_reason"]=="QUOTE_EXPIRED"
    assert not summary["decisions"] and complete["decisions"]
    assert summary["current"]["summary"]["portfolio_guard"]["risk_stop"]
    assert "optimizer" not in summary["current"]["summary"] and "optimizer" in complete["current"]["summary"]
    depth = "/api/markets/depth?cached=true"
    evidence = "/api/portfolio/evaluation?cached=true"
    assert client.get(depth).json() is None and client.get(evidence).json() is None
    refresh_screen_metrics(service,MARKET_DEPTH_KEY)
    refresh_screen_metrics(service,EVALUATION_KEY)
    assert client.get(depth).json()["captured_at"]
    assert client.get(evidence).json()["observations"]==0


def test_dispatch_uses_doubled_capacity_without_exceeding_research_backlog(services):
    _, service = services
    with service.db.transaction() as conn:
        upsert_instruments(conn,[
            dict(symbol=f"AL{i}",name=f"Company {i}",country="US",source_url="fixture",observed_at=now())
            for i in range(60)
        ])
    for i in range(7):
        service.queue.enqueue("research",{"symbol":f"AL{i}"},f"existing:{i}")
    assert service.scheduler.dispatch("test-dispatch")["queued"]==41
    assert service.scheduler.dispatch("test-dispatch-2")=={"queued":0,"reason":"RESEARCH_BACKLOG"}
    assert service.universe.depth()["regional_page_budget"]==50


def test_research_job_generates_dossier_and_downloads_history(services,monkeypatch):
    client, service = services
    from hashlib import sha256
    from finding_alphas.research.service import canonical
    def observe(identifier,symbol,parameters):
        snapshot = sample(identifier) | {
            "name":"Empresa de prueba","status":"COMPLETE","reporting_currency":"EUR","annual":[],
            "company":{"officers":[{"name":"Directivo de prueba","role":"CEO"}]},"version":"test",
        }
        stamp = now()
        snapshot["quote"] |= {"observed_at":stamp.isoformat(),"source":"https://example.com","provider":"Fixture"}
        snapshot["history_ref"] = service.history.write(symbol,stamp.isoformat(),[
            {"at":stamp,"close":51.34,"adjusted_close":51.34,"volume":1500}])
        snapshot["market_series"] = {"source":"fixture"}
        digest = sha256(canonical(snapshot).encode()).hexdigest()
        service.db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,%s,%s,%s,%s)",
                           (identifier,symbol,stamp,Jsonb(snapshot,dumps=canonical),digest))
        return snapshot
    monkeypatch.setattr(service.research,"analyze",observe)
    queued = client.post("/api/research",json={"symbol":"ABC"}).json()
    assert Worker(service).run_once()
    result = client.get("/api/jobs/"+queued["id"]).json()
    assert result["state"]=="DONE"
    assert result["result"]["report"]["pages"]>=29
    root = "/api/research/"+queued["id"]
    pdf = client.get(root+"/download/pdf")
    assert pdf.status_code==200 and len(PdfReader(BytesIO(pdf.content)).pages)==result["result"]["report"]["pages"]
    assert client.get(root+"/history").json()["items"][0]["close"]==51.34


def test_legal_entity_completes_partial_dossier_by_lei(services,monkeypatch):
    client, service = services
    lei = "5493008E81TB1MN1VT78"
    source = "https://api.gleif.org/api/v1/lei-records/"+lei
    name = "Ingka Holding B.V. 株式会社"
    listing = dict(symbol="LEI."+lei,name=name,country="NL",source_url=source,observed_at=now(),
                   country_basis="ISSUER_DOMICILE",issuer={"lei":lei,"source":source,"status":"ACTIVE"})
    monkeypatch.setattr(service.providers,"legal_entities",lambda query:[listing])
    assert client.post("/api/instruments/expand",json={"q":lei}).status_code == 202
    worker = Worker(service)
    assert worker.run_once()
    result = client.get("/api/instruments",params={"q":lei}).json()
    assert result["exact_symbol"] == listing["symbol"]
    request = client.post("/api/research",json={"symbol":lei}).json()
    assert worker.run_once()
    job = client.get("/api/jobs/"+request["id"]).json()
    assert job["state"] == "DONE", job
    root = "/api/research/"+request["id"]
    assert client.get(root).json()["quote"] is None
    assert client.get(root+"/history").status_code == 404
    assert client.get(root+"/download/xlsx").status_code == 200
    response = client.get(root+"/download/pdf")
    pdf = PdfReader(BytesIO(response.content))
    assert len(pdf.pages) >= 29
    assert "DATO NO DISPONIBLE EN EL DOCUMENTO" in pdf.pages[0].extract_text().replace("\n"," ")
    assert lei in pdf.pages[2].extract_text()
    assert "株式会社" in pdf.pages[2].extract_text()
    assert client.get("/api/markets/depth").json()["legal_records_local"] == 1


def test_catalog_quote_survives_repeated_pages_and_supports_uncovered_listing(services,monkeypatch):
    client, service = services
    symbol = "TEST.MC"
    stamp = now()-timedelta(minutes=3)
    row = dict(symbol=symbol,name="Empresa de prueba",country="ES",source_url="https://example.com",observed_at=stamp,
               currency="EUR")
    fresh = Quote(symbol,Decimal("17.25"),"EUR",stamp,"https://example.com","fixture","regularMarketPrice",stamp)
    old_stamp = stamp-timedelta(days=1)
    stale = Quote(symbol,Decimal("9"),"EUR",old_stamp,"https://example.com","fixture","regularMarketPrice",old_stamp)
    pages = iter([[row | {"screen_quote":fresh}],[row | {"screen_quote":stale}]])
    monkeypatch.setattr(service.providers,"screen",lambda *args:(next(pages),0,1))
    for _ in range(2):
        assert service.universe.refresh({"source":"yahoo","country":"es"})["dated_quotes"] == 1
    assert client.get("/api/markets/depth").json()["dated_quotes"] == 1

    def unavailable(*args,**kwargs):
        raise SourceError("fixture","indisponible")

    for method in ("quote","history","yahoo_profile"):
        monkeypatch.setattr(service.providers,method,unavailable)
    request = client.post("/api/research",json={"symbol":symbol}).json()
    assert Worker(service).run_once()
    root = "/api/research/"+request["id"]
    snapshot = client.get(root).json()
    assert Decimal(snapshot["quote"]["price"]) == fresh.price
    assert snapshot["controls"]["execution_quote_available"] is False
    assert snapshot["valuation"]["status"] == "INCOMPLETE"
    assert client.get(root+"/download/pdf").status_code == 200


def test_active_manager_buys_holds_overweights_trims_and_exits(forecast_scenario,services):
    client, service = services
    db = service.db
    db.execute("""
        INSERT INTO paper_account(id,initial_cents,cash_cents,reserve_cents,write_authority,enabled,managed)
        VALUES(1,2500000,2500000,0,true,true,true)
    """)

    class Market(Prices):
        def quote(self,symbol):
            stamp = now()
            return Quote(symbol,Decimal(100),"EUR",stamp,"source","fixture","observed",stamp,
                         True,stamp+timedelta(hours=2))

    service.ledger = PaperLedger(db,Market())
    service.manager = PortfolioManager(service)

    def research(upside,momentum):
        identifier = uuid4()
        snapshot = sample(identifier)
        stamp = now()
        snapshot.update(status="COMPLETE",reporting_currency="EUR",market_series={"currency":"EUR"},
                        signals={"return_63":momentum,"peak_to_last":.25})
        snapshot["quote"].update(price="100")
        snapshot["valuation"].update(upside=upside)
        snapshot["valuation"]["uncertainty"].update(p10=80 if upside>0 else 40)
        snapshot["risks"].update(annualized_volatility=.16)
        snapshot["metrics"].update(fcf_margin=.11,free_cash_flow=70e6,daily_turnover_eur=5e6)
        rows = [dict(at=stamp-timedelta(days=160-i),close=100+i/5,
                     adjusted_close=100+i/5+((i%5)-2)*.2,volume=2000) for i in range(160)]
        snapshot["history_ref"] = service.history.write("ABC",stamp.isoformat(),rows)
        db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,'ABC',%s,%s,'fixture')",
                   (identifier,stamp,Jsonb(snapshot)))

    def cycle(action,*,executed=True):
        key = uuid4()
        service.manager.cycle(key)
        service.manager.cycle(key)
        row = db.one("SELECT action,status,document FROM manager_decision WHERE run_id=%s",(key,))
        assert row["action"]==action,row
        assert row["status"]==("EXECUTED" if executed else "OBSERVED")
        return key,row

    research(.50,.12)
    _, purchase = cycle("BUY")
    first_units = purchase["document"]["target_units"]
    assert first_units>7  # The old 3% entry cap no longer prevents deployment.
    assert purchase["document"]["execution"]["amount_cents"]<=int(2_500_000*.10)
    service.ledger.mark("ABC")
    cycle("HOLD",executed=False)
    db.execute("UPDATE paper_event SET at=now()-interval '2 hours'")
    _, added = cycle("OVERWEIGHT")
    total_units = added["document"]["target_units"]
    assert total_units>first_units
    assert added["document"]["execution"]["quantity"]==total_units-first_units
    manager = client.get("/api/portfolio/manager").json()
    position, = manager["positions"]
    assert position["units"]==total_units and position["lot_count"]==2
    assert position["value_cents"]==total_units*10000 and position["unrealized_cents"]<0
    assert position["nav_weight"]<=.155
    assert manager["nav"]["available_cents"]==manager["nav"]["cash_cents"]
    assert manager["current"]["summary"]["candidate_review_limit"]==321
    root = "/api/portfolio/positions/ABC"
    detail = client.get(root).json()
    assert detail["position"]==position and len(detail["lots"])==2
    export = client.get(root+"/download")
    assert export.headers["content-disposition"]=='attachment; filename="posicion-ABC.json"'
    assert len(export.json()["movements"])==2
    assert len(export.json()["manager_decisions"])==3
    assert export.json()["analyses"][0]["snapshot"]["symbol"]=="ABC"
    db.execute("UPDATE paper_event SET at=now()-interval '2 hours'")
    research(.01,-.10)
    _, young = cycle("HOLD",executed=False)
    assert young["document"]["reasons"][0]=="MINIMUM_HOLD_PERIOD"
    db.execute("UPDATE paper_event SET at=now()-interval '31 days'")
    _, aged = cycle("HOLD",executed=False)
    assert not aged["document"]["cash_comparison"]["positive_cash_advantage"]
    research(-.05,-.10)
    _, trim = cycle("TRIM")
    assert 0<trim["document"]["target_units"]<total_units
    research(-.30,-.24)
    last,closed = cycle("EXIT")
    assert closed["document"]["target_units"]==0
    assert closed["document"]["thesis"]["status"] == "INVALIDATED"
    assert closed["document"]["thesis"]["previous_analysis_id"] is not None
    state = service.ledger.state()
    assert not state["lots"] and len(state["events"])==4
    assert client.get(root).status_code==404
    assert client.get(root+"?include_closed=true").json()["position"]["status"]=="CLOSED"
    assert client.get("/api/portfolio/closed-positions").json()[0]["symbol"]=="ABC"
    assert state["account"]["cash_cents"]<state["account"]["initial_cents"]
    assert client.get("/api/portfolio/manager").json()["nav"]["complete"]
    report = client.get(f"/api/portfolio/manager/runs/{last}/download")
    assert report.status_code==200 and report.json()["decisions"][0]["action"]=="EXIT"


def test_managed_free_call_recovers_after_costs_and_rechecks_thesis(services):
    client, service = services
    db = service.db
    stamp = now()
    db.execute("""
        INSERT INTO paper_account(id,initial_cents,cash_cents,reserve_cents,write_authority,enabled,managed)
        VALUES(1,2500000,2450000,0,true,true,true)
    """)
    opening_id = str(uuid4())
    db.execute("INSERT INTO paper_event VALUES('start',%s,'BUY','ABC',50000,%s)",
               (stamp-timedelta(days=31),Jsonb({"quantity":5})))
    db.execute("INSERT INTO paper_lot VALUES('start','ABC','CIK:123',5,50000,'USA','VALUE',%s,true)",(opening_id,))

    class Market(Prices):
        def quote(self,symbol):
            at = now()
            return Quote(symbol,Decimal(220),"EUR",at,"source","fixture","observed",at,True,at+timedelta(hours=1))

    service.ledger = PaperLedger(db,Market())
    service.manager = PortfolioManager(service)
    service.ledger.mark("ABC")
    history = service.history.write("ABC",stamp.isoformat(),[
        dict(at=stamp-timedelta(days=180-i),close=200+i/10,adjusted_close=200+i/10+(i%3)*.1,volume=2000)
        for i in range(160)])

    def observe(upside: float, momentum: float):
        identifier = uuid4()
        snapshot = sample(identifier)
        snapshot.update(status="COMPLETE",reporting_currency="EUR",market_series={"currency":"EUR"},
                        signals={"return_63":momentum,"peak_to_last":.10},history_ref=history)
        snapshot["quote"]["price"] = "220"
        snapshot["metrics"].update(fcf_margin=.11,free_cash_flow=70e6,daily_turnover_eur=5e6)
        snapshot["valuation"].update(upside=upside)
        snapshot["valuation"]["uncertainty"]["p10"] = 220
        snapshot["risks"]["annualized_volatility"] = .16
        db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,'ABC',%s,%s,'fixture')",
                   (identifier,snapshot["as_of"],Jsonb(snapshot)))
        return str(identifier)

    current_analysis = observe(.50,.12)
    first = uuid4()
    service.manager.cycle(first)
    service.manager.cycle(first)
    recovery = client.get(f"/api/portfolio/manager/runs/{first}/download").json()["decisions"][0]
    assert recovery["action"] == "FREE_CALL"
    assert recovery["status"] == "EXECUTED"
    document = recovery["document"]
    assert document["thesis"]["analysis_id"] == current_analysis
    assert document["thesis"]["entry_analysis_ids"] == [opening_id]
    assert document["thesis"]["status"] == "VALIDATED_QUANTITATIVE"
    sale = document["execution"]
    assert sale["quantity"] == 3 and document["target_units"] == 2
    assert sale["proceeds_cents"] - sale["incremental_reserve_cents"] >= 50_000
    assert sale["incremental_reserve_cents"] > 0 and sale["fees_cents"] > 0
    assert db.one("SELECT count(*) AS n FROM paper_event WHERE kind='SELL'")["n"] == 1
    with db.transaction() as conn:
        lots = conn.execute("SELECT * FROM paper_lot WHERE symbol='ABC'").fetchall()
        assert position_capital(conn,"ABC",lots)["state"] == "RECOVERED"
    db.execute("UPDATE paper_event SET at=now()-interval '2 hours' WHERE kind='SELL'")
    review = uuid4()
    service.manager.cycle(review)
    state = db.one("SELECT action,document FROM manager_decision WHERE run_id=%s",(review,))
    assert state["action"] == "HOLD"
    assert state["document"]["capital_recovery"]["state"] == "RECOVERED"
    assert state["document"]["thesis"]["previous_status"] == "VALIDATED_QUANTITATIVE"
    observe(-.31,-.24)
    close = uuid4()
    service.manager.cycle(close)
    state = db.one("SELECT action,status,document FROM manager_decision WHERE run_id=%s",(close,))
    assert state["action"] == "EXIT" and state["status"] == "EXECUTED"
    assert state["document"]["thesis"]["status"] == "INVALIDATED"
    assert not service.ledger.state()["lots"]


def test_portfolio_marks_expose_unpriced_positions_and_closed_market():
    stamp = now()
    account = {"initial_cents":2500000,"cash_cents":2480000,"reserve_cents":1000}
    held = {"symbol":"ABC","units":3,"cost_cents":20000}
    missing = nav_document(account,[held],stamp)
    assert missing["net_nav_cents"] is None and missing["missing"]==["ABC"]
    quote = {"observed_at":(stamp-timedelta(minutes=5)).isoformat(),"session_open":False}
    mark = {"unit_eur":"70","status":"OBSERVED","quote":quote,"fx":{"date":stamp.date().isoformat()}}
    priced = nav_document(account,[held|{"mark":mark}],stamp)
    assert priced["net_nav_cents"]==2500000
    assert priced["positions"][0]["status"]=="LAST_CLOSE"
    assert order_quote_reason(mark,stamp)=="SESSION_NOT_OPEN"
    quote["session_open"] = True
    quote["observed_at"] = (stamp-timedelta(minutes=40)).isoformat()
    assert order_quote_reason(mark,stamp)=="QUOTE_EXPIRED"


def test_parallel_nav_updates_keep_a_coherent_minute(services):
    _, service = services
    db = service.db
    db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    with ThreadPoolExecutor(max_workers=4) as pool:
        measured = list(pool.map(lambda _:portfolio_nav(db,persist=True),range(12)))
    assert all(row["net_nav_cents"]==2500000 for row in measured)
    recorded = db.one("SELECT document FROM paper_nav ORDER BY at DESC LIMIT 1")["document"]
    assert recorded["captured_at"]==max(row["captured_at"] for row in measured)
