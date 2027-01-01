from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from finding_alphas.api.app import build_app
from finding_alphas.jobs import worker as worker_module
from test_rebuild_integration import services


def test_embedded_worker_starts_after_schema_commit_and_stops_before_pool_closes(services,monkeypatch):
    from finding_alphas.jobs.worker import Worker
    _,service=services
    observed=[];started=Event()
    def run(self,stop,**kwargs):
        # Query proves the schema and shared pool exist before background work.
        observed.append(self.services.db.one("SELECT count(*) AS n FROM app_config")["n"])
        started.set();stop.wait(5)
        observed.append(self.services.db.one("SELECT 1 AS n")["n"])
    monkeypatch.setattr(Worker,"run",run)
    app=build_app(service.db.settings,with_worker=True)
    with TestClient(app) as client:
        assert started.wait(3) and app.state.worker_thread.is_alive()
        assert client.get("/api/portfolio/orderbook-coverage").status_code==200
    assert not app.state.worker_thread.is_alive() and observed==[0,1]


def test_worker_renews_lease_until_job_finishes(services,monkeypatch):
    _,service = services
    queue = service.queue
    queued = queue.enqueue("backtest",{},"long-test-job")
    worker = worker_module.Worker(service)
    started,renewed,release = Event(),Event(),Event()
    renew = queue.renew
    original_lease = []

    def handle(job):
        original_lease.append(job["lease_until"])
        started.set()
        if not release.wait(8):
            raise RuntimeError("El trabajo de prueba no recibió la señal de salida.")
        return {"finished":True}

    def record_renewal(job):
        updated = renew(job)
        if updated and started.is_set():
            renewed.set()
        return updated

    monkeypatch.setattr(worker_module,"LEASE_RENEW_SECONDS",0.05)
    monkeypatch.setattr(worker,"handle",handle)
    monkeypatch.setattr(queue,"renew",record_renewal)

    with ThreadPoolExecutor(max_workers=1) as pool:
        processing = pool.submit(worker.run_once)
        try:
            assert renewed.wait(4)
            row = service.db.one("SELECT lease_until,attempts FROM job WHERE id=%s",(queued["id"],))
            assert row["lease_until"]>original_lease[0] and row["attempts"]==1
            assert queue.claim() is None
        finally:
            release.set()
        assert processing.result(timeout=4)
    job = queue.get(queued["id"])
    assert job["state"]=="DONE" and job["result"]=={"finished":True}


def test_manager_reports_fresh_and_stale_scheduler_activity(services):
    client,service = services
    url = "/api/portfolio/manager?compact=true"
    initial = client.get(url).json()
    assert initial["heartbeat"] is None and initial["scheduler_active"] is False

    service.scheduler.tick()
    active = client.get(url).json()
    assert active["scheduler_active"] is True
    assert active["heartbeat"]["value"]["launch_authority"] is True

    service.db.execute("UPDATE app_config SET updated_at=now()-interval '3 minutes' WHERE key='worker_heartbeat'")
    stale = client.get(url).json()
    assert stale["heartbeat"] is not None and stale["scheduler_active"] is False


def test_slow_evidence_lookup_does_not_hold_operational_jobs(services,monkeypatch):
    from psycopg.errors import QueryCanceled

    _,service = services
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")

    def slow_lookup(slot):
        kinds = {row["kind"] for row in service.db.all("SELECT kind FROM job")}
        assert {"manage","nav","dispatch"} <= kinds
        assert service.db.one("SELECT value FROM app_config WHERE key='worker_heartbeat'")
        raise QueryCanceled("fixture")

    monkeypatch.setattr(service.scheduler,"dispatch_outcomes",slow_lookup)
    service.scheduler.tick()
