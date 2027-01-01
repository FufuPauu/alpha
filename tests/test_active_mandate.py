"""Deployment, continuous research and execution are separate, verifiable behaviours."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from uuid import uuid4

import numpy as np
import pytest

from test_rebuild_integration import services,sample,Prices
from test_manager_revision import seed_position
from finding_alphas.db import now,Jsonb,upsert_instruments
from finding_alphas.portfolio.allocation import Candidate,optimize,INDIVIDUAL_LIMIT,MAX_EQUITY_WEIGHT,POLICY
from finding_alphas.portfolio.mandate import cash_readout,deployment_state,minimum_cash_cents
from finding_alphas.portfolio.quotes import planning_quote_reason
from finding_alphas.portfolio.settlement import order_quote_reason
from finding_alphas.portfolio.ledger import PaperLedger
from finding_alphas.portfolio.manager import PortfolioManager
from finding_alphas.market_data.models import Quote
from finding_alphas.research.service import RESEARCH_VERSION


def test_new_mandate_can_deploy_above_75_percent_without_exceeding_15_point_5():
    assets = [Candidate(str(i),"USA" if i<6 else "EUROPE","VALUE" if i%2 else "SMALL_MID",0,.10,.2) for i in range(12)]
    returns = np.random.default_rng(17).normal(.0001,.012,(150,12))
    result = optimize(assets,returns,equity_target=.82,turnover_budget=.90)
    assert result is not None and MAX_EQUITY_WEIGHT>.82
    assert sum(result["weights"].values())>=.82-1e-8
    assert max(result["weights"].values())<=INDIVIDUAL_LIMIT==.155
    assert sum(w for s,w in result["weights"].items() if int(s)<6)<=.65+1e-8


def test_deployment_shortfall_is_visible_instead_of_breaching_position_limits():
    result = optimize([Candidate("ONLY","USA","VALUE",0,.10,.2)],np.zeros((100,1)),
                      equity_target=.80,turnover_budget=.90)
    assert result["weights"]["ONLY"]==pytest.approx(.10)
    assert result["deployment_capacity_gap"]==pytest.approx(.70)


def test_available_cash_reconciles_floor_mandate_and_latest_review_block():
    nav = dict(available_cents=620936,cash_cents=624659,reserved_cents=3723,risk_nav_cents=2514458,
               net_nav_cents=2524545,captured_at=now().isoformat())
    review = dict(at=now(),summary=dict(portfolio_guard={"buy_blocker":"VOLATILITY_BUY_GUARD"},
                  risk_controls={"recent_current_volatility":.1435,"target_annual_volatility":.12},
                  opportunity_flow={"eligible_candidates":52,"sized_purchases":0,"executed_purchases":0}))
    report = cash_readout(nav,{"remaining_cents":142185,"status":"BEHIND_DEADLINE"},review)
    assert minimum_cash_cents(2514458) == report["funded_minimum_cash_cents"] == 125723
    assert report["cash_for_remaining_target_cents"] == 142185
    assert report["cash_above_mandate_cents"] == 353028
    assert report["executed"] == 0 and report["eligible"] == 52 and report["blocker"] == "VOLATILITY_BUY_GUARD"
    small = cash_readout(nav|{"available_cents":100},{"remaining_cents":142185},None)
    assert small["funded_minimum_cash_cents"] == 100
    assert small["cash_for_remaining_target_cents"] == small["cash_above_mandate_cents"] == 0


def test_friday_close_is_usable_for_monday_planning_but_cannot_execute():
    clock = datetime(2026,11,23,11,tzinfo=timezone.utc)
    mark = dict(quote=dict(observed_at="2026-11-20T21:00:00+00:00",retrieved_at=clock.isoformat(),
        session_open=False,session_start="2026-11-23T14:30:00+00:00",exchange_timezone="America/New_York"),
        fx=dict(date="2026-11-20"))
    assert planning_quote_reason(mark,clock) is None
    assert order_quote_reason(mark,clock)=="SESSION_NOT_OPEN"
    later = clock+timedelta(hours=4)
    mark["quote"]["session_open"] = True
    mark["quote"]["retrieved_at"] = later.isoformat()
    assert planning_quote_reason(mark,later)=="QUOTE_EXPIRED"


def test_buzzi_displays_as_one_position_and_uses_fresher_verified_reference(services):
    from finding_alphas.portfolio.ledger import issuer_already_held
    from finding_alphas.portfolio.marks import portfolio_nav
    client,service=services
    stamp=now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    for symbol,price,age in (("BZU.MI","45",15),("0NVQ.IL","44",40)):
        service.db.execute("INSERT INTO paper_lot VALUES(%s,%s,%s,13,58487,'EUROPE','VALUE','legacy',true)",
                           (symbol,symbol,"SYMBOL:"+symbol))
        mark=Quote(symbol,Decimal(price),"EUR",stamp-timedelta(minutes=age),"fixture","fixture","observed",stamp,
                   True,stamp+timedelta(hours=2),stamp-timedelta(hours=1))
        mark_doc=dict(quote=mark.document(),unit_eur=price,fx={"date":str(stamp.date())},status="OBSERVED" if age<25 else "STALE")
        with service.db.transaction() as conn:
            PaperLedger.store_mark(conn,symbol,mark.observed_at,mark_doc)
    portfolio=client.get("/api/portfolio/manager?compact=true").json()
    position,=portfolio["positions"]
    assert position["symbol"]=="BZU.MI" and position["units"]==26 and position["lot_count"]==2
    assert position["value_cents"]==26*4500 and position["isin"]=="IT0001347308"
    london=client.get("/api/portfolio/positions/0NVQ.IL").json()["position"]
    assert london["units"]==13 and london["native_quote"]["price"]=="44" and london["reference_symbol"]=="BZU.MI"
    assert "0NVQ.IL" in portfolio_nav(service.db)["reference_buffers"]
    with service.db.transaction() as conn:
        assert issuer_already_held(conn,{"symbol":"BZU.MI"},[{"symbol":"0NVQ.IL"}])
    first=client.post("/api/portfolio/marks/refresh").json()
    assert client.post("/api/portfolio/marks/refresh").json()["id"]==first["id"]


def test_verified_holiday_close_keeps_portfolio_marks_complete_until_reopening(monkeypatch):
    from finding_alphas.adapters import providers
    from finding_alphas.portfolio.marks import nav_document

    clock = datetime(2026,11,27,9,tzinfo=timezone.utc)
    previous = datetime(2026,11,25,21,tzinfo=timezone.utc)
    opens = datetime(2026,11,27,14,30,tzinfo=timezone.utc)
    closes = datetime(2026,11,27,18,tzinfo=timezone.utc)
    monkeypatch.setattr(providers,"now",lambda:clock)
    provider = providers.Providers(None)
    meta = dict(instrumentType="EQUITY",regularMarketPrice=100,regularMarketTime=previous.timestamp(),
                currency="USD",exchangeTimezoneName="America/New_York",
                currentTradingPeriod={"regular":{"start":opens.timestamp(),"end":closes.timestamp()}})
    daily = dict(timestamp=[(previous-timedelta(hours=6,minutes=30)).timestamp()],
                 indicators={"quote":[{"close":[100.00001]}]})
    monkeypatch.setattr(provider,"chart",lambda *args,**kwargs:(daily,meta,"fixture",clock))
    quote = provider.quote("ABC").document()
    assert quote["last_regular_close_date"]=="2026-11-25"
    mark = dict(status="OBSERVED",quote=quote,unit_eur="91",fx={"date":"2026-11-25"})
    account = dict(initial_cents=2500000,cash_cents=2400000,reserve_cents=0)
    lots = [dict(symbol="ABC",units=10,cost_cents=95000,mark=mark)]
    assert nav_document(account,lots,clock)["complete"]
    assert order_quote_reason(mark,clock)=="SESSION_NOT_OPEN"
    assert planning_quote_reason(mark,opens)=="QUOTE_EXPIRED"
    assert planning_quote_reason(mark,clock+timedelta(minutes=11))=="QUOTE_EXPIRED"
    mark["quote"] = quote | {"last_regular_close_date":None}
    assert not nav_document(account,lots,clock)["complete"]
    daily["timestamp"].append(opens.timestamp())
    daily["indicators"]["quote"][0]["close"].append(None)
    assert provider.quote("ABC").last_regular_close_date=="2026-11-25"
    meta["regularMarketPrice"] = 101
    assert provider.quote("ABC").last_regular_close_date is None


def test_portfolio_uses_completed_close_instead_of_a_late_trade(services, monkeypatch):
    from finding_alphas.adapters import providers

    _, service = services
    opened = datetime(2026, 12, 4, 8, tzinfo=timezone.utc)
    closed = opened + timedelta(hours=8, minutes=30)
    reported = closed + timedelta(hours=1)
    clock = reported + timedelta(minutes=10)
    monkeypatch.setattr(providers, "now", lambda: clock)
    provider = providers.Providers(None)
    meta = dict(instrumentType="EQUITY", regularMarketPrice=10500, regularMarketTime=reported.timestamp(),
                currency="GBp", exchangeTimezoneName="Europe/London",
                currentTradingPeriod={"regular":{"start":opened.timestamp(),"end":closed.timestamp()}})
    chart = {"timestamp":[opened.timestamp()], "indicators":{"quote":[{"close":[10000]}]}}
    monkeypatch.setattr(provider, "chart", lambda *args, **kwargs: (chart, meta, "fixture", clock))
    raw = provider.quote("ABC").document()
    close = provider.valuation_quote("ABC").document()
    assert raw["price"] == "105.0"
    assert close["price"] == "100.0" and close["observed_at"] == closed.isoformat()
    mark = dict(status="OBSERVED", quote=close, unit_eur="120", fx={"date":"2026-12-04"})
    assert planning_quote_reason(mark, clock) is None
    assert order_quote_reason(mark, clock) == "SESSION_NOT_OPEN"
    with service.db.transaction() as conn:
        late_mark = mark | {"quote":raw}
        PaperLedger.store_mark(conn, "ABC", reported, late_mark)
        PaperLedger.store_mark(conn, "ABC", closed, mark)
        PaperLedger.store_mark(conn, "ABC", reported, late_mark)
    assert service.db.one("SELECT document FROM paper_mark WHERE symbol='ABC'")["document"] == mark

    # An intraday snapshot retrieved before the end cannot supply a close.
    monkeypatch.setattr(provider, "chart", lambda *args, **kwargs: (chart, meta, "fixture", closed-timedelta(seconds=1)))
    assert provider.valuation_quote("ABC").price_basis == "regularMarketPrice"


def test_continuous_review_does_not_require_trades_in_unchanged_valid_positions():
    assets = [Candidate("HELD","USA","VALUE",.10,.155,.1,minimum=.10)]
    returns = np.random.default_rng(7).normal(.0002,.012,(150,1))
    for _ in range(12):
        result = optimize(assets,returns,equity_target=.10,turnover_budget=0)
        assert result["turnover"]<=1e-7  # LP feasibility tolerance, far below a whole-share ticket.
        assert result["weights"]["HELD"]==pytest.approx(.10)


def test_deployment_deadline_and_starting_liquidity_are_persistent(services):
    _,service = services
    clock = now()
    nav = dict(net_nav_cents=2500000,available_cents=2500000,observed_holdings_cents=0)
    first = deployment_state(service.db,nav,clock)
    later = deployment_state(service.db,nav | {"net_nav_cents":3000000,"observed_holdings_cents":500000},clock+timedelta(days=14))
    assert first["target_fraction"]==.80
    assert first["target_cash_cents"]==2000000
    assert datetime.fromisoformat(first["deadline"])-clock==timedelta(days=13)
    assert later["started_at"]==first["started_at"] and later["deadline"]==first["deadline"]
    assert later["net_deployed_cents"]==0  # Price gains cannot masquerade as cash deployed.
    assert later["status"]=="BEHIND_DEADLINE" and later["pace_deficit_cents"]==2000000


def test_control_lane_is_not_starved_by_higher_priority_research(services):
    _,service = services
    research = service.queue.enqueue("research",{"symbol":"ABC"},"research",priority=99)
    control = service.queue.enqueue("manage",{},"manage",priority=8)
    assert service.queue.claim(kinds=["manage","mark","dispatch"])["id"]==control["id"]
    assert service.queue.claim(kinds=["research","universe"])["id"]==research["id"]


def test_background_priority_aging_runs_waiting_models_without_delaying_control(services):
    _,service = services
    model = service.queue.enqueue("alpha_pipeline",{},"model",priority=5)
    discovery = service.queue.enqueue("research",{},"discovery",priority=6)
    control = service.queue.enqueue("manage",{},"manage",priority=8)
    service.db.execute("UPDATE job SET due_at=now()-interval '3 minutes' WHERE id=%s",(model["id"],))
    assert service.queue.claim(age_priority=True)["id"]==control["id"]
    assert service.queue.claim(age_priority=True)["id"]==model["id"]
    assert service.queue.claim(age_priority=True)["id"]==discovery["id"]


def test_pending_portfolio_reviews_coalesce_and_manual_priority_is_kept(services):
    _,service = services
    first = service.queue.enqueue("manage",{},"scheduled",priority=8)
    second = service.queue.enqueue("manage",{},"manual",priority=14)
    assert first["id"]==second["id"]
    leased = service.queue.claim(kinds=["manage"])
    assert leased["priority"]==14
    assert service.queue.enqueue("manage",{},"new-evidence",priority=8)["id"]!=leased["id"]


def test_automatic_research_has_one_actual_job_per_symbol_even_with_concurrent_producers(services):
    from concurrent.futures import ThreadPoolExecutor
    _,service = services
    def add(i):
        return service.queue.enqueue("research",{"symbol":"ABC","automatic":True},f"producer:{i}",priority=i)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = list(pool.map(add,range(8)))
    assert len({j["id"] for j in jobs})==1
    assert service.db.one("SELECT count(*) AS n,max(priority) AS priority FROM job")==dict(n=1,priority=7)
    manual = service.queue.enqueue("research",{"symbol":"ABC","model":{"discount_rate":.12}},"manual",priority=15)
    assert manual["id"]!=jobs[0]["id"]


def test_dispatch_refreshes_promising_old_models_without_an_18_hour_idle_gap(services):
    _,service = services
    stamp = now()
    with service.db.transaction() as conn:
        upsert_instruments(conn,[dict(symbol=s,name=s,country="US",currency="USD",provider_cap=1e9,
                                     source_url="fixture",observed_at=stamp) for s in ["PROMISING","UNKNOWN"]])
    identifier = uuid4()
    snapshot = sample(identifier) | dict(symbol="PROMISING",version="research-2.3",status="COMPLETE",reporting_currency="USD")
    service.db.execute("INSERT INTO analysis VALUES(%s,'PROMISING',%s,%s,'fixture',now())",(identifier,stamp,Jsonb(snapshot)))
    service.db.execute("UPDATE instrument SET last_researched_at=%s WHERE symbol='PROMISING'",(stamp,))
    assert service.scheduler.dispatch("refill")["queued"]==2
    rows = service.db.all("SELECT payload,priority FROM job ORDER BY priority DESC,created_at")
    assert rows[0]["payload"]["symbol"]=="PROMISING"
    assert rows[0]["payload"]["reason"]=="PROMISING_MODEL_REFRESH"
    assert service.scheduler.dispatch("refill-again")["queued"]==0


def test_manager_api_exposes_persisted_research_and_does_not_call_a_watchlist_a_purchase(services):
    client,service = services
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    job = service.queue.enqueue("research",{"symbol":"ABC","automatic":True,"reason":"PROMISING_MODEL_REFRESH"},priority=6)
    run = uuid4()
    service.db.execute("INSERT INTO manager_run(id,summary) VALUES(%s,%s)",(run,Jsonb({"policy":POLICY})))
    document = dict(current_units=0,target_units=0,action="WAIT",reasons=["NEEDS_FRESH_FUNDAMENTALS"])
    service.db.execute("INSERT INTO manager_decision VALUES(%s,'ABC',NULL,'WAIT','OBSERVED',%s)",(run,Jsonb(document)))
    view = client.get("/api/portfolio/manager").json()
    assert view["research_pipeline"]["jobs"][0]["id"]==str(job["id"])
    assert view["research_pipeline"]["jobs"][0]["reason"]=="PROMISING_MODEL_REFRESH"
    assert view["purchase_plans"]==[]
    assert view["limits"]["max_position_weight"]==.155
    assert view["research_pipeline"]["refill_cadence_seconds"]==60


def test_concentration_is_reduced_even_when_fundamentals_are_incomplete(services):
    _,service = services
    stamp,_ = seed_position(service,price="600")
    class Market(Prices):
        def quote(self,symbol):
            at=now()
            return Quote(symbol,Decimal(600),"EUR",at,"fixture","fixture","observed",at,True,at+timedelta(hours=1))
    service.ledger = PaperLedger(service.db,Market())
    service.manager = PortfolioManager(service)
    run = uuid4()
    service.manager.cycle(run)
    decision = service.db.one("SELECT * FROM manager_decision WHERE run_id=%s",(run,))
    assert decision["action"]=="TRIM" and decision["status"]=="EXECUTED"
    from finding_alphas.portfolio.marks import portfolio_nav
    nav = portfolio_nav(service.db)
    assert nav["observed_holdings_cents"]/nav["net_nav_cents"]<=.155


@pytest.mark.parametrize("open_alternative",[False,True])
def test_closed_market_produces_a_conditional_plan_without_displacing_open_orders(forecast_scenario,services,open_alternative):
    _,service = services
    stamp = now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    class Closed(Prices):
        def quote(self,symbol):
            if symbol=="OPEN":
                return Quote(symbol,Decimal(100),"EUR",stamp,"fixture","fixture","observed",stamp,
                             True,stamp+timedelta(hours=8))
            return Quote(symbol,Decimal(100),"EUR",stamp,"fixture","fixture","observed",stamp,
                         False,stamp+timedelta(hours=8),stamp+timedelta(hours=2))
    service.ledger = PaperLedger(service.db,Closed())
    service.manager = PortfolioManager(service)
    identifier = uuid4()
    snapshot = sample(identifier) | dict(version=RESEARCH_VERSION,status="COMPLETE",reporting_currency="EUR",
        market_series={"currency":"EUR"},signals={"return_63":.12,"peak_to_last":.25})
    snapshot["quote"]["price"]="100"
    snapshot["valuation"]["uncertainty"].update(p10=80,relative_interval_width=.3)
    snapshot["risks"]["annualized_volatility"] = .16
    snapshot["history_ref"] = service.history.write("ABC",stamp.isoformat(),[
        dict(at=stamp-timedelta(days=160-i),close=100+i*.1,adjusted_close=100+i*.1+(i%3)*.75,volume=1000) for i in range(150)])
    service.db.execute("INSERT INTO analysis VALUES(%s,'ABC',%s,%s,'fixture',now())",(identifier,snapshot["as_of"],Jsonb(snapshot)))
    if open_alternative:
        other = uuid4()
        competitor = snapshot | dict(id=str(other),symbol="OPEN",cik=456,country="ES",
            valuation=snapshot["valuation"] | {"upside":.45})
        service.db.execute("INSERT INTO analysis VALUES(%s,'OPEN',%s,%s,'fixture',now())",
                           (other,snapshot["as_of"],Jsonb(competitor)))
    run = uuid4()
    service.manager.cycle(run)
    decision = service.db.one("SELECT * FROM manager_decision WHERE run_id=%s AND symbol='ABC'",(run,))
    if open_alternative:
        executed = service.db.one("SELECT status FROM manager_decision WHERE run_id=%s AND symbol='OPEN'",(run,))
        assert executed["status"]=="EXECUTED"
        assert [lot["symbol"] for lot in service.ledger.state()["lots"]]==["OPEN"]
        assert decision["action"]=="WAIT" and "SESSION_NOT_OPEN" in decision["document"]["reasons"]
        return
    assert decision["action"]=="BUY" and decision["status"]=="DEFERRED"
    assert decision["document"]["target_units"]>0 and decision["document"]["purchase_preview"]["total_cents"]>=55000
    assert decision["document"]["settlement_reason"]=="SESSION_NOT_OPEN"
    assert not service.ledger.state()["lots"]


def test_saved_and_deferred_decisions_survive_a_new_review(services):
    client,service = services
    old,new = uuid4(),uuid4()
    stamp = now()
    document = dict(name="Empresa anterior",current_units=0,target_units=6,reasons=["SESSION_NOT_OPEN"])
    service.db.execute("INSERT INTO manager_run(id,at,summary) VALUES(%s,%s,%s)",(old,stamp-timedelta(minutes=2),Jsonb({"policy":POLICY})))
    service.db.execute("INSERT INTO manager_decision VALUES(%s,'OLD',NULL,'BUY','DEFERRED',%s)",(old,Jsonb(document)))
    assert client.post(f"/api/portfolio/manager/saved/{old}/OLD").status_code==200
    service.db.execute("INSERT INTO manager_run(id,at,summary) VALUES(%s,%s,%s)",(new,stamp,Jsonb({"policy":POLICY})))
    service.db.execute("INSERT INTO manager_decision VALUES(%s,'OLD',NULL,'WAIT','OBSERVED',%s)",
                       (new,Jsonb(document|{"target_units":0,"reasons":["QUOTE_EXPIRED"]})))
    view=client.get("/api/portfolio/manager?decisions_only=true").json()
    assert not view["purchase_plans"]
    assert [p["id"] for p in view["previous_purchases"]]==[str(old)]
    history=client.get(f"/api/portfolio/manager/decisions?before={new}&q=Empresa&status=DEFERRED").json()
    assert [(r["id"],r["document"]["target_units"]) for r in history["rows"]]==[(str(old),6)]
    assert [row["id"] for row in client.get("/api/portfolio/manager/saved").json()]==[str(old)]
    assert client.post(f"/api/portfolio/manager/saved/{old}/OLD?saved=false").status_code==200
    assert client.get("/api/portfolio/manager/saved").json()==[]


def test_manual_review_attaches_to_running_work_and_remains_visible(services):
    client,service = services
    queued=service.queue.enqueue("manage",{},"automatic-review")
    job=service.queue.claim(kinds=["manage"])
    assert client.post("/api/portfolio/manager/review").json()["id"]==str(queued["id"])
    assert client.get("/api/portfolio/manager?compact=true").json()["review_job"]["state"]=="RUNNING"
    service.queue.finish(job,{"status":"COMPLETE"})
    assert client.post("/api/portfolio/manager/review").json()["id"]!=str(queued["id"])


@pytest.mark.parametrize("age_minutes,allowed,archive_fallback",[(45,True,False),(45,True,True),(120,False,False)])
def test_stale_holding_is_frozen_and_only_a_bounded_reference_allows_other_buys(forecast_scenario,
        services,monkeypatch,age_minutes,allowed,archive_fallback):
    from finding_alphas.portfolio import ledger,manager,marks,settlement

    _,service = services
    stamp,_ = seed_position(service)
    clock = stamp+timedelta(hours=2)
    for module in (ledger,manager,marks,settlement):
        monkeypatch.setattr(module,"now",lambda:clock)

    class Market(Prices):
        def quote(self,symbol):
            return Quote(symbol,Decimal(100),"EUR",clock-timedelta(minutes=age_minutes) if symbol=="ABC" else clock,
                         "fixture","fixture","observed",clock,True,clock+timedelta(hours=1),
                         clock-timedelta(hours=3),"UTC",trade_matches_daily_bar=True)

    service.ledger = PaperLedger(service.db,Market())
    service.manager = PortfolioManager(service)
    history = service.history.write("ABC",stamp.isoformat(),[
        dict(at=stamp-timedelta(days=160-i),close=100+i*.1,adjusted_close=100+i*.1+(i%3)*.75,volume=1000)
        for i in range(150)])
    if archive_fallback:
        prices = {str((stamp-timedelta(days=151-i)).date()):100+i*.1 for i in range(150)}
        service.db.execute("INSERT INTO evaluation_capture VALUES('held-risk','ABC',%s,%s)",
                           (stamp,Jsonb(dict(base_currency="EUR",prices=prices))))
    for symbol,cik,country in (("ABC",123,"US"),("NEW",456,"ES")):
        identifier = uuid4()
        snapshot = sample(identifier) | dict(symbol=symbol,cik=cik,country=country,status="COMPLETE",sector="Technology",
            reporting_currency="EUR",history_ref=history,market_series={"currency":"EUR"},signals={"return_63":.12})
        snapshot["quote"]["price"]="100"
        if symbol=="ABC" and archive_fallback:
            snapshot.pop("history_ref")
        snapshot["valuation"]["uncertainty"].update(p10=80,relative_interval_width=.3)
        snapshot["risks"]["annualized_volatility"]=.16
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                           (identifier,symbol,snapshot["as_of"],Jsonb(snapshot)))
    run = uuid4()
    summary = service.manager.cycle(run)
    assert summary["portfolio_guard"]["marks_complete"] is allowed
    assert ("ABC" in summary["portfolio_guard"]["reference_buffers"]) is allowed
    assert [row["symbol"] for row in service.db.all("SELECT symbol FROM paper_event WHERE id<>'opening'")] == (
        ["NEW"] if allowed else [])
    nav = marks.portfolio_nav(service.db)
    assert nav["complete"] is False
    assert nav["allocation_ready"] is allowed


def test_thirteen_day_synthetic_campaign_deploys_over_75_percent_without_churn(forecast_scenario,services,monkeypatch):
    import finding_alphas.portfolio.manager as manager_module
    import finding_alphas.portfolio.ledger as ledger_module
    import finding_alphas.portfolio.settlement as settlement_module
    import finding_alphas.portfolio.marks as marks_module
    _,service = services
    base = now()
    clock = [base]
    for module in [manager_module,ledger_module,settlement_module,marks_module]:
        monkeypatch.setattr(module,"now",lambda:clock[0])
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    class Market(Prices):
        def quote(self,symbol):
            at = clock[0]
            return Quote(symbol,Decimal(100),"EUR",at,"fixture","fixture","observed",at,True,at+timedelta(hours=8))
    service.ledger = PaperLedger(service.db,Market())
    service.manager = PortfolioManager(service)
    history = service.history.write("fixture",base.isoformat(),[
        dict(at=base-timedelta(days=180-i),close=100+i*.1,
             adjusted_close=100+i*.1+(i%3)*.75,volume=100000) for i in range(180)])
    def observe():
        for index in range(12):
            symbol = ("US" if index<6 else "EU")+str(index)
            identifier = uuid4()
            snapshot = sample(identifier) | dict(symbol=symbol,cik=1000+index,name=symbol,
                version=RESEARCH_VERSION,status="COMPLETE",as_of=clock[0].isoformat(),
                country="US" if index<6 else "ES",reporting_currency="EUR",history_ref=history,
                market_series={"currency":"EUR"},signals={"return_63":.12,"peak_to_last":.25})
            snapshot["quote"]["price"]="100"
            snapshot["valuation"]["uncertainty"].update(p10=80,relative_interval_width=.30)
            snapshot["risks"]["annualized_volatility"] = .16
            snapshot["metrics"].update(free_cash_flow=1e8,daily_turnover_eur=1e7)
            service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                               (identifier,symbol,clock[0],Jsonb(snapshot)))
    for day in range(13):
        clock[0] = base+timedelta(days=day)
        observe()
        summary = service.manager.cycle(uuid4())
        if day==0:
            assert summary["counts"]["EXECUTED"]>=2  # One manager cycle can allocate multiple issuers.
        nav = marks_module.portfolio_nav(service.db)
        for position in nav["positions"]:
            assert position["value_cents"]/nav["net_nav_cents"]<=.155+1e-8
        assert nav["cash_cents"]>=nav["reserved_cents"]
    assert summary["deployment"]["net_deployed_cents"]>2500000*.75,summary["deployment"]
    assert nav["observed_holdings_cents"]/nav["net_nav_cents"]>.75
    # More reviews of the same theses at the same instant must not manufacture trades.
    count = service.db.one("SELECT count(*) AS n FROM paper_event")["n"]
    for _ in range(8):
        service.manager.cycle(uuid4())
    assert service.db.one("SELECT count(*) AS n FROM paper_event")["n"]==count
    assert service.db.one("SELECT count(*) AS n FROM paper_event WHERE kind='SELL'")["n"]==0
    import json
    print("SYNTHETIC_DEPLOYMENT_VERIFICATION "+json.dumps(dict(days=13,
        starting_cash_cents=2500000,net_deployed_cents=summary["deployment"]["net_deployed_cents"],
        equity_weight=nav["observed_holdings_cents"]/nav["net_nav_cents"],
        max_position_weight=max(p["value_cents"]/nav["net_nav_cents"] for p in nav["positions"]),
        stable_review_extra_trades=0,sales=0,scope="Synthetic mechanism verification, not a return backtest")))


def test_overdue_deployment_does_not_turn_incomplete_research_into_a_purchase(services):
    _,service = services
    stamp = now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    from finding_alphas.portfolio.mandate import MANDATE_VERSION
    campaign = dict(version=MANDATE_VERSION,started_at=(stamp-timedelta(days=14)).isoformat(),
                    deadline=(stamp-timedelta(days=1)).isoformat(),starting_available_cents=2500000,target_fraction=.8)
    service.db.execute("INSERT INTO app_config(key,value) VALUES('deployment_mandate',%s)",(Jsonb(campaign),))
    identifier = uuid4()
    snapshot = sample(identifier) | dict(status="INCOMPLETE",version=RESEARCH_VERSION)
    snapshot["valuation"]["status"]="INCOMPLETE"
    service.db.execute("INSERT INTO analysis VALUES(%s,'ABC',%s,%s,'fixture',now())",(identifier,snapshot["as_of"],Jsonb(snapshot)))
    summary = service.manager.cycle(uuid4())
    assert summary["deployment"]["status"]=="BEHIND_DEADLINE"
    assert summary["deployment"]["unplanned_due_cents"]>0
    assert not service.ledger.state()["lots"]
    assert service.ledger.state()["account"]["cash_cents"]==2500000
