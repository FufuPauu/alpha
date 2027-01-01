"""Model boundary, chronology, real Qlib evaluation and compatible OHLCV storage."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from types import SimpleNamespace

import numpy as np
import pytest

from test_rebuild_integration import services
from finding_alphas.adapters import financial_models as gateway
from finding_alphas.adapters.parquet import HistoryStore
from finding_alphas.api.schemas import FinancialModelsRequest


STAMP=datetime(2026,11,26,tzinfo=timezone.utc)


def packet():
    return dict(as_of=STAMP.isoformat(),dates=["2026-11-24","2026-11-25"],prices={"A":[100.,102.]},benchmark=[100.,101.])


@pytest.mark.parametrize("mutation",["future","duplicate","nan","negative","mismatch","too_many_texts","partial_ohlc"])
def test_invalid_model_inputs_never_reach_a_worker(mutation,monkeypatch):
    value=packet()
    if mutation=="future":value["dates"][-1]="2026-11-26"
    if mutation=="duplicate":value["dates"][-1]=value["dates"][0]
    if mutation=="nan":value["prices"]["A"][-1]=float("nan")
    if mutation=="negative":value["prices"]["A"][-1]=-1
    if mutation=="mismatch":value["prices"]["A"].pop()
    if mutation=="too_many_texts":value["texts"]=["test"]*9
    if mutation=="partial_ohlc":value["candles"]={"A":[dict(at="2026-11-25T10:00:00+00:00",open=10,high=9,low=8,close=10)]}
    def forbidden(*args,**kwargs):pytest.fail("Invalid input invoked the model subprocess")
    monkeypatch.setattr(gateway.subprocess,"run",forbidden)
    with pytest.raises(ValueError):gateway.run_model("qlib",value)


def test_model_output_cannot_self_authorize_and_secrets_are_removed(monkeypatch,tmp_path):
    monkeypatch.setattr(gateway,"ROOT",tmp_path)
    monkeypatch.setattr(gateway,"capabilities",lambda:dict(engines={"qlib":dict(inference_assets_ready=True)}))
    monkeypatch.setenv("ALPHAS_DATABASE_URL","private-dsn")
    monkeypatch.setenv("PRIVATE_API_KEY","private-api-key")
    monkeypatch.setenv("HF_TOKEN","private-token")
    def process(*args,**kwargs):
        assert not any(word in k for k in kwargs["env"] for word in ("DATABASE_URL","API_KEY","HF_TOKEN"))
        assert kwargs["env"]["HF_HUB_OFFLINE"]=="1" and kwargs["env"]["OMP_NUM_THREADS"]=="1"
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(status="OK",execution_eligible=True,approval_state="APPROVED")),stderr="")
    monkeypatch.setattr(gateway.subprocess,"run",process)
    result=gateway.run_model("qlib",packet())
    assert not result["execution_eligible"] and result["approval_state"]=="RESEARCH_ONLY"


def test_runtime_model_slot_prevents_concurrent_heavy_processes(monkeypatch,tmp_path):
    monkeypatch.setattr(gateway,"ROOT",tmp_path)
    with gateway._model_slot() as first:
        assert first
        with gateway._model_slot() as second:assert not second


def test_history_store_reads_old_rows_and_preserves_new_ohlcv(tmp_path):
    history=HistoryStore(tmp_path)
    old=[dict(at=STAMP-timedelta(days=2),close=100.,adjusted_close=100.,volume=1000.)]
    legacy=history.write("OLD",STAMP,old)
    assert history.read(legacy)==old
    new=[dict(old[0],open=99.,high=101.,low=98.)]
    enriched=history.write("NEW",STAMP,new)
    assert history.read(enriched)==new


def test_hub_request_has_finite_engine_and_symbol_budgets():
    with pytest.raises(ValueError):FinancialModelsRequest(engines=["unknown"])
    with pytest.raises(ValueError):FinancialModelsRequest(engines=[])
    with pytest.raises(ValueError):FinancialModelsRequest(symbols=[str(i) for i in range(9)])
    assert FinancialModelsRequest(symbols=["aapl","AAPL"]).symbols==["AAPL"]


def test_hub_routes_queue_research_without_moving_capital(services):
    client,service=services
    before=service.db.one("SELECT count(*) AS n FROM paper_event")["n"]
    assert client.get("/api/portfolio/financial-models").status_code==200
    response=client.post("/api/portfolio/financial-models",json=dict(engines=["qlib","finbert"],symbols=["AAPL"]))
    assert response.status_code==202
    assert service.db.one("SELECT kind FROM job WHERE id=%s",(response.json()["id"],))["kind"]=="financial_models"
    assert service.db.one("SELECT count(*) AS n FROM paper_event")["n"]==before
    assert client.post("/api/portfolio/financial-models",json=dict(engines=["unknown"])).status_code==422
    job=service.queue.claim(kinds=["financial_models"])
    from finding_alphas.db import now
    assert job["lease_until"]-now()>timedelta(minutes=29)


def test_quant_suite_queues_all_requested_engines_and_keeps_a_trace(services):
    client,service=services
    body=dict(tradingview_symbol="NASDAQ:AAPL",book_symbol="BTC-USD")
    assert client.get("/api/portfolio/quant-suite").json()["jobs"]==[]
    first=client.post("/api/portfolio/quant-suite",json=body)
    assert first.status_code==202
    assert client.post("/api/portfolio/quant-suite",json=body).json()==first.json()
    jobs=client.get("/api/portfolio/quant-suite").json()["jobs"]
    assert {job["kind"] for job in jobs}=={
        "quant_mode","alpha_pipeline","quant_integrations","financial_models","neural_refresh","quant_research"}
    exports={job["kind"]:service.queue.get(job["id"])["payload"] for job in jobs}
    assert exports["financial_models"]["engines"]==list(gateway.ENGINES)
    assert exports["quant_integrations"]==body|{"finrl":True}
    assert exports["quant_mode"]["neural"] and exports["alpha_pipeline"]["graph"]
    assert not service.db.all("SELECT * FROM paper_event")


def test_partial_model_run_keeps_other_engine_features_and_dates(services,monkeypatch):
    from finding_alphas.db import Jsonb
    from finding_alphas.research import financial_models
    from finding_alphas.research.alphas import alpha_manifest

    _,service=services
    prices={(STAMP.date()-timedelta(days=i+1)).isoformat():100+i for i in range(140)}
    for symbol in ("ABC","ACWI"):
        service.db.execute("INSERT INTO evaluation_capture VALUES(%s,%s,%s,%s)",
            (symbol,symbol,STAMP,Jsonb(dict(base_currency="EUR",prices=prices))))
    monkeypatch.setattr(financial_models,"now",lambda:STAMP)
    monkeypatch.setattr(financial_models,"run_model",lambda engine,*args,**kwargs:
        dict(status="TSFM_FORECAST_COMPUTED",
             forecasts={"ABC":dict(chronos_sample_mean=.03,timesfm_cumulative_point=.04)})
        if engine=="tsfm" else dict(status="QLIB_RESEARCH_EVALUATED",latest_active_return={"ABC":.01}))
    financial_models.run_financial_models(service.db,engines=["tsfm"],symbols=["ABC"],as_of=STAMP)
    later=STAMP+timedelta(days=6)
    monkeypatch.setattr(financial_models,"now",lambda:later)
    financial_models.run_financial_models(service.db,engines=["qlib"],symbols=["ABC"],as_of=later)
    context=service.db.one("SELECT value FROM app_config WHERE key='financial_model_context:ABC'")["value"]
    snapshot=dict(id="case",as_of=later.isoformat(),metrics={},financial_model_context=context)
    values=alpha_manifest(snapshot,later.isoformat())["values"]
    assert (values["qlib_return_5"],values["tsfm_return_5"],values["timesfm_return_5"])==(.01,.03,.04)
    values=alpha_manifest(snapshot,(later+timedelta(days=2)).isoformat())["values"]
    assert values["qlib_return_5"]==.01
    assert values["tsfm_return_5"] is None and values["timesfm_return_5"] is None


def test_scheduled_model_batch_retries_a_busy_worker(services,monkeypatch):
    from finding_alphas.db import Jsonb, now
    from finding_alphas.jobs.worker import Worker
    from finding_alphas.research import financial_models

    _,service=services
    service.scheduler.tick()
    queued=service.db.one("SELECT payload FROM job WHERE kind='financial_models'")
    assert queued["payload"]["engines"]==list(gateway.ENGINES)
    stamp=now()
    prices={(stamp.date()-timedelta(days=i+1)).isoformat():100+i for i in range(140)}
    for symbol in ("ABC","ACWI"):
        service.db.execute("INSERT INTO evaluation_capture VALUES(%s,%s,%s,%s)",
                           (symbol,symbol,stamp,Jsonb(dict(base_currency="EUR",prices=prices))))
    service.db.execute("DELETE FROM job WHERE kind='financial_models'")
    job=service.queue.enqueue("financial_models",{"engines":["qlib"],"symbols":["ABC"]},"busy-models")
    monkeypatch.setattr(financial_models,"run_model",lambda *a,**k:{"status":"MODEL_WORKER_BUSY"})
    monkeypatch.setattr(service,"providers",None)
    assert Worker(service).run_once(kinds=["financial_models"])
    assert service.queue.get(job["id"])["state"]=="RETRY"
    assert service.queue.get(job["id"])["attempts"]==0
    service.db.execute("UPDATE job SET created_at=now()-interval '3 hours',due_at=now() WHERE id=%s",(job["id"],))
    assert Worker(service).run_once(kinds=["financial_models"])
    assert service.queue.get(job["id"])["attempts"]==1
    assert service.db.one("SELECT 1 FROM app_config WHERE key=%s",(financial_models.KEY,)) is None


def qlib_packet():
    rng=np.random.default_rng(19);days=np.busday_offset(np.datetime64("2021-01-04"),np.arange(480))
    return dict(as_of=STAMP.isoformat(),dates=[str(d) for d in days],
        prices={s:(100*np.cumprod(1+rng.normal(.0003,.01,len(days)))).tolist() for s in ("A","B")},
        benchmark=(100*np.cumprod(1+rng.normal(.0002,.008,len(days)))).tolist())


def test_actual_qlib_never_trains_on_the_outer_test_period():
    if not gateway.PYTHON.is_file():pytest.skip("Optional isolated Qlib environment absent")
    original=qlib_packet()
    first=gateway.run_model("qlib",original)
    if first["status"]=="MODEL_WORKER_BUSY":pytest.skip("Another model inference is running")
    assert first["status"]=="QLIB_RESEARCH_EVALUATED",first
    changed=deepcopy(original)
    for values in changed["prices"].values():
        for i in range(420,len(values)):values[i]*=1+.2*(i-419)/60
    second=gateway.run_model("qlib",changed)
    assert second["status"]=="QLIB_RESEARCH_EVALUATED",second
    assert first["model_artifact"]==second["model_artifact"]
    assert first["outer_mse"]!=second["outer_mse"]
    assert first["segments"]["train"][1]<first["segments"]["valid"][0]<first["segments"]["test"][0]
    assert not first["execution_eligible"]
