from uuid import uuid4

from test_rebuild_integration import hub_services as services
from finding_alphas.db import Jsonb
from finding_alphas.jobs.worker import Worker
from finding_alphas.research.service import RESEARCH_VERSION


def test_screener_keeps_filters_and_deduplicates_across_pages(services,monkeypatch):
    from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
    client, svc = services
    calls = []
    def call(tool,args):
        assert tool=="screen" and args["filters"]==[dict(field="roic",min=.2)]
        calls.append((args.get("cursor"),args["pageSize"]))
        if args["pageSize"]>2:
            raise FinancialHubMCPError("RESPUESTA_DEMASIADO_GRANDE")
        ids, cursor = {None:([1,2],"p2"),"p2":([2,3],"p3"),"p3":([4],"p4")}[args.get("cursor")]
        rows = [dict(symbol=f"A{i}",listingId=i,fundamentals=dict(roic=.25)) for i in ids]
        return dict(structuredContent=dict(data=dict(data=rows,nextCursor=cursor,total=7)))
    monkeypatch.setattr(svc.financial_hub_mcp,"call_tool",call)
    result = client.get("/api/screener?limit=4&metric=roic&minimum=0.2").json()
    assert calls==[(None,4),(None,2),("p2",2),("p3",1)]
    assert [r["listing_id"] for r in result["results"]]==[1,2,3,4]
    assert result["total"]==7 and result["next_cursor"]=="p4"
    assert len({r["capture"]["sha256"] for r in result["results"]})==3


def test_screener_stops_on_repeated_cursor(services,monkeypatch):
    client, svc = services
    def call(tool,args):
        rows = [dict(symbol="ABC",listingId=1)]
        return dict(structuredContent=dict(data=dict(data=rows,nextCursor="same",total=2)))
    monkeypatch.setattr(svc.financial_hub_mcp,"call_tool",call)
    result = client.get("/api/screener?limit=50").json()
    assert result["count"]==1 and len(result["results"][0]["captures"])==2


def test_manual_research_reuses_active_job_only_for_identical_assumptions(services):
    client, svc = services
    def submit(**parameters):
        response = client.post("/api/research",json={"symbol":"ABC.XNAS",**parameters})
        assert response.status_code == 202
        return response.json()["id"]
    first = submit()
    svc.db.execute("UPDATE job SET created_at=now()-interval '10 minutes' WHERE id=%s",(first,))
    assert submit()==first
    assert submit(years=9)!=first
    svc.db.execute("UPDATE job SET state='FAILED' WHERE id=%s",(first,))
    assert submit()!=first


def test_partial_history_search_offset_and_job_type(services):
    client, svc = services
    for symbol in ("ACME","BETA","DELTA"):
        job = svc.queue.enqueue("research",dict(symbol=symbol))
        svc.db.execute("UPDATE job SET state='DONE',result=%s WHERE id=%s",
                       (Jsonb(dict(status="PRICE_ONLY",name="Example "+symbol,symbol=symbol,
                                   synthesis=dict(net_ev=.02,conservative_ev=-.05))),job["id"]))
    items = client.get("/api/price-studies?q=Example&limit=2").json()
    rest = client.get("/api/price-studies?q=Example&limit=2&offset=2").json()
    assert len(items)==2 and len(rest)==1
    assert {row["symbol"] for row in items+rest}=={"ACME","BETA","DELTA"}
    assert client.get("/api/price-studies?q=beta").json()[0]["net_ev"]==.02
    assert client.get("/api/price-studies?offset=-1").status_code==422


def test_recovery_is_bounded_and_respects_pause_and_newer_results(services):
    client, svc = services
    svc.db.execute("INSERT INTO paper_account VALUES(1,10000,10000,0,false,false,NULL,true)")
    def previous(symbol,days,status=None,automatic=True):
        svc.db.execute("""INSERT INTO job(id,kind,payload,key,state,priority,created_at,result)
            VALUES(%s,'research',%s,%s,%s,2,now()-%s*interval '1 day',%s)""",
            (uuid4(),Jsonb(dict(symbol=symbol,automatic=automatic)),f"hub-auto:{uuid4()}",
             "DONE" if status else "FAILED",days,Jsonb(dict(status=status))))
    for symbol in ["A","B","C","D","E","F","BAD/SYMBOL","OK"]:
        previous(symbol,2)
    previous("OK",1,"COMPLETE")
    previous("MANUAL",1.5,automatic=False)
    previous("NEW",.5)
    previous("OLD",8,"PRICE_ONLY")
    previous("RECENT",3,"PRICE_ONLY")
    svc.db.execute("""INSERT INTO app_config(key,value) VALUES('hub_autonomy','{"active":false}')""")
    svc.scheduler.tick()
    assert not svc.db.one("SELECT 1 FROM job WHERE key LIKE 'hub-recover:%'")
    svc.db.execute("DELETE FROM app_config WHERE key='hub_autonomy'")
    svc.scheduler.tick()
    svc.scheduler.tick()
    rows = svc.db.all("SELECT payload FROM job WHERE key LIKE 'hub-recover:%'")
    symbols = {r["payload"]["symbol"] for r in rows}
    assert len(rows)==len(symbols)==5 and "OLD" in symbols
    assert symbols <= set("ABCDEF")|{"OLD"}
    assert client.get("/api/portfolio/autonomy").json()["recovery"]["pending"]==5


def test_hourly_watch_follows_listing_even_if_symbol_changes(services,monkeypatch):
    from datetime import datetime,timezone,timedelta
    from finding_alphas.jobs import scheduler
    from finding_alphas.portfolio.hub_simulation import KEY,empty_book
    client, svc = services
    svc.db.execute("INSERT INTO paper_account VALUES(1,10000,10000,0,false,false,NULL,true)")
    book = empty_book(10000)
    book["pending"]["ISIN"] = dict(symbol="ABC.XNAS",listing=42,budget=1000)
    svc.db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s)",(KEY,Jsonb(book)))
    svc.db.execute("""INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash)
        VALUES(%s,'ABC',now(),%s,'test')""",(uuid4(),Jsonb(dict(version=RESEARCH_VERSION,
        isin="ISIN",company=dict(listing_id=42)))))
    stamp = datetime(2026,12,30,7,tzinfo=timezone.utc)
    monkeypatch.setattr(scheduler,"now",lambda:stamp)
    svc.scheduler.tick()
    svc.scheduler.tick()
    assert svc.db.one("SELECT count(*) n FROM job WHERE kind='hub_monitor'")["n"]==1
    stamp += timedelta(hours=1)
    svc.scheduler.tick()
    assert svc.db.one("SELECT count(*) n FROM job WHERE kind='hub_monitor'")["n"]==2
    assert svc.db.one("SELECT count(*) n FROM job WHERE kind='research'")["n"]==1
    dashboard = client.get("/api/portfolio/autonomy").json()
    assert dashboard["watches"]["42"]["state"]=="QUEUED"
    assert dashboard["workload"]["waiting"]==1


def test_managed_hub_round_reviews_without_reports_once_per_slot(services):
    client, svc = services
    svc.db.execute("INSERT INTO paper_account VALUES(1,10000,10000,0,false,false,NULL,true)")
    for _ in range(2):
        assert svc.scheduler.tick()["status"] == "HUB_RESEARCH_ONLY"
    assert Worker(svc).run_once(kinds=["manage"])
    svc.scheduler.tick()
    assert not Worker(svc).run_once(kinds=["manage"])
    assert svc.db.one("SELECT count(*) AS n FROM job WHERE kind='universe'")["n"] == 1
    summary = svc.db.one("SELECT summary FROM manager_run")["summary"]
    assert summary["status"] == "MCP_REVIEW_ONLY"
    assert not summary["execution"] and summary["candidate_reviews"] == 0
    run = svc.db.one("SELECT id FROM manager_run")["id"]
    assert svc.manager.hub_review(run) == summary
    assert svc.db.one("SELECT count(*) AS n FROM manager_run")["n"] == 1
    assert not svc.db.one("SELECT 1 FROM paper_event")


def test_hub_activity_distinguishes_latest_from_last_success(services):
    client, svc = services
    for minutes, status in [(1500, "QLIB_RESEARCH_EVALUATED"), (15, "QLIB_RESEARCH_EVALUATED"),
                            (5, "MODEL_TIME_BUDGET")]:
        snapshot = dict(version=RESEARCH_VERSION, external_engines=dict(results=dict(qlib=dict(status=status))))
        svc.db.execute("""INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash)
            VALUES(%s,'ABC',now()-%s*interval '1 minute',%s,'test')""", (uuid4(), minutes, Jsonb(snapshot)))
    data = client.get("/api/sources/financial-hub-mcp/pipeline").json()
    activity = data["activity_24h"]
    assert activity["reports"] == 2 and not data["execution_ready"]
    assert len(activity["engines"]) == 6
    qlib = activity["engines"]["qlib"]
    assert qlib["latest_status"] == "MODEL_TIME_BUDGET"
    assert qlib["completed"] == 1 and qlib["last_success_symbol"] == "ABC"
    assert activity["engines"]["finer"]["last_success_at"] is None



def test_approved_research_queues_review_even_if_pdf_fails(services, monkeypatch):
    _, svc = services
    identifier = uuid4()
    monkeypatch.setattr(svc.research, "analyze", lambda *args: dict(id=str(identifier), status="COMPLETE"))

    def fail(*args):
        raise ValueError("render failed")

    monkeypatch.setattr(svc.reports, "create", fail)
    for _ in range(2):
        result = Worker(svc).handle(dict(kind="research", id=identifier, payload=dict(symbol="ABC")))
        assert result["analysis_id"] == str(identifier)
        assert result["report"] == dict(status="RENDER_FAILED",retry_on_download=True)
    assert svc.db.one("SELECT count(*) AS n FROM job WHERE kind='manage'")["n"] == 1
