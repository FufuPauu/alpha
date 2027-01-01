"""Bounded optional-model process gateway; model code never enters the manager."""
from contextlib import contextmanager
from datetime import datetime,timezone
import json
from math import isfinite
import os
from pathlib import Path
import subprocess
import sys


ROOT=Path(__file__).resolve().parents[3]
FOLDER=ROOT/"integrations/financial_models"
PYTHON=ROOT/".runtime/financial-models"/("Scripts/python.exe" if sys.platform=="win32" else "bin/python")
ENGINES=("qlib","kronos","tsfm","finbert","fingpt","finer")
REQUIRED={"qlib":(),"kronos":("kronos","kronos_tokenizer"),"tsfm":("chronos","timesfm"),
          "finbert":("finbert",),"fingpt":("fingpt","fingpt_base"),"finer":("finer",)}


def catalog():
    return json.loads((FOLDER/"catalog.json").read_text(encoding="utf-8"))


def capabilities():
    registry=catalog();engines={}
    for name,spec in registry["repositories"].items():
        weights={}
        for key in REQUIRED[name]:
            directory=ROOT/".runtime/financial-model-weights"/key
            try:
                manifest=json.loads((directory/"download-manifest.json").read_text(encoding="utf-8"))
                ready=(manifest["revision"]==registry["models"][key]["revision"] and
                    all((directory/f).is_file() and (directory/f).stat().st_size==v["bytes"] for f,v in manifest["files"].items()))
            except (OSError,KeyError,ValueError):ready=False
            weights[key]=dict(ready=ready,repository=registry["models"][key]["repository"],license=registry["models"][key]["license"])
        source=(ROOT/".runtime/vendor"/spec["folder"])
        engines[name]=spec|dict(source_present=(source/"README.md").is_file(),weights=weights,
            environment_present=PYTHON.is_file(),inference_assets_ready=PYTHON.is_file() and (source/"README.md").is_file() and all(v["ready"] for v in weights.values()),
            execution_eligible=False,automatic=True,
            task_ready=False if name=="finer" else None,
            pending="FiNER-139 supervised XBRL head" if name=="finer" else None)
    return dict(version=registry["version"],engines=engines,
        resource_policy=dict(numeric_threads=1,max_assets=8,max_context=512,max_texts=8,
                             concurrent_model_processes=1,network_during_inference=False,fingpt_min_available_gib=6))


def validate_packet(packet):
    cutoff=datetime.fromisoformat(packet["as_of"])
    if cutoff.tzinfo is None:raise ValueError("Model inputs require an aware availability time")
    if not isinstance(packet.get("horizon",5),int) or not 1<=packet.get("horizon",5)<=21:raise ValueError("Horizon budget")
    dates=packet.get("dates",[]);prices=packet.get("prices",{})
    if len(dates)>512 or len(prices)>8:raise ValueError("Panel budget")
    parsed=[datetime.fromisoformat(d).date() for d in dates]
    if parsed!=sorted(set(parsed)) or any(d>=cutoff.date() for d in parsed):raise ValueError("Daily panel includes future or unfinished sessions")
    for row in [*prices.values(),*([packet["benchmark"]] if packet.get("benchmark") is not None else [])]:
        if len(row)!=len(dates) or not all(isfinite(v) and v>0 for v in row):raise ValueError("Invalid positive-price panel")
    texts=packet.get("texts",[])
    if len(texts)>8 or any(not isinstance(t,str) or not 1<=len(t)<=4000 for t in texts):raise ValueError("Text budget")
    candles=packet.get("candles",{})
    if len(candles)>4:raise ValueError("OHLCV asset budget")
    for rows in candles.values():
        if len(rows)>256:raise ValueError("OHLCV context budget")
        previous=None
        for row in rows:
            at=datetime.fromisoformat(row["at"])
            if at.tzinfo is None or at.date()>=cutoff.date() or previous is not None and at<=previous:raise ValueError("Unfinished or unordered OHLCV")
            values=[row[k] for k in ("open","high","low","close")]
            if not all(isfinite(v) and v>0 for v in values) or row["low"]>min(row["open"],row["close"]) or row["high"]<max(row["open"],row["close"]):raise ValueError("OHLCV range")
            if row.get("volume") is not None and (not isfinite(row["volume"]) or row["volume"]<0):raise ValueError("Volume domain")
            previous=at
    return packet


@contextmanager
def _model_slot():
    directory=ROOT/".runtime/financial-model-workspace";directory.mkdir(parents=True,exist_ok=True)
    with (directory/"inference.lock").open("a+b") as stream:
        stream.seek(0,os.SEEK_END)
        if not stream.tell():stream.write(b"0");stream.flush()
        stream.seek(0)
        try:
            if sys.platform=="win32":
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:yield True
        finally:
            stream.seek(0)
            if sys.platform=="win32":msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def run_model(engine,packet,*,timeout=120):
    if engine not in ENGINES:raise ValueError("Unsupported financial model")
    validate_packet(packet)
    ready=capabilities()["engines"][engine]
    if not ready["inference_assets_ready"]:
        return dict(status="MODEL_ASSETS_NOT_INSTALLED",engine=engine,execution_eligible=False)
    env={k:v for k,v in os.environ.items() if not any(w in k.upper() for w in
        ("TOKEN","SECRET","PASSWORD","DATABASE_URL","API_KEY","PYTHONPATH","PYTHONHOME"))}
    env.update(PYTHONIOENCODING="utf-8",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
        WANDB_MODE="disabled",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1",TOKENIZERS_PARALLELISM="false")
    with _model_slot() as acquired:
        if not acquired:return dict(status="MODEL_WORKER_BUSY",engine=engine,execution_eligible=False)
        try:
            process=subprocess.run([str(PYTHON),"-I",str(FOLDER/"worker.py")],input=json.dumps(packet|dict(engine=engine),allow_nan=False),
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",env=env,cwd=ROOT,
                timeout=min(600,max(10,timeout)),creationflags=(subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS) if sys.platform=="win32" else 0)
            if process.returncode or len(process.stdout)>2_000_000:
                return dict(status="MODEL_PROCESS_FAILED",engine=engine,execution_eligible=False,
                            diagnostic=process.stderr[-600:])
            result=json.loads(process.stdout)
            # Third-party responses never confer order permission.
            return result|dict(execution_eligible=False,approval_state="RESEARCH_ONLY")
        except subprocess.TimeoutExpired:return dict(status="MODEL_TIME_BUDGET",engine=engine,execution_eligible=False)
        except (ValueError,OSError):return dict(status="MODEL_PROCESS_UNAVAILABLE",engine=engine,execution_eligible=False)
