"""Optional engines use a separate interpreter; no heavy imports in the manager."""
import json
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT=Path(__file__).resolve().parents[3]
VENV_BIN = ("Scripts","python.exe") if sys.platform=="win32" else ("bin","python")
INTEGRATION_PYTHON=ROOT/".runtime"/"quant-integrations"/Path(*VENV_BIN)
NAUTILUS_PYTHON=ROOT/".runtime"/"nautilus"/Path(*VENV_BIN)
NODE=ROOT/".runtime"/"tools"/"node-v22.23.5-win-x64"/"node.exe"


def _reject_json_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def run_engine(engine,packet, *, timeout=75):
    if engine not in {"gs_quant","finrl","nautilus"}:raise ValueError("Unsupported optional engine")
    python = NAUTILUS_PYTHON if engine=="nautilus" else INTEGRATION_PYTHON
    module = "nautilus_replay" if engine=="nautilus" else "external_quant_worker"
    if not python.is_file():return dict(status="ISOLATED_ENVIRONMENT_NOT_INSTALLED",operational=False)
    env=dict(os.environ,PYTHONPATH=str(ROOT/"src"),PYTHONIOENCODING="utf-8",MPLBACKEND="Agg",
        OMP_NUM_THREADS="1",MKL_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1")
    # External analytics has no reason to receive the portfolio's secrets.
    for key in list(env):
        if any(word in key.upper() for word in ("TOKEN","SECRET","PASSWORD","DATABASE_URL","API_KEY")):
            env.pop(key)
    try:
        process=subprocess.run([str(python),"-m","finding_alphas.research."+module],
            input=json.dumps(dict(packet,engine=engine),allow_nan=False),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            text=True,encoding="utf-8",timeout=min(120,max(5,timeout)),cwd=ROOT,env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=="win32" else 0)
        if len(process.stdout)>2_000_000:return dict(status="OPTIONAL_OUTPUT_LIMIT",operational=False)
        if process.returncode:
            return dict(status="OPTIONAL_ENGINE_FAILED",operational=False,exit_code=process.returncode)
        result = json.loads(process.stdout,parse_constant=_reject_json_constant)
        if not isinstance(result,dict) or not isinstance(result.get("status"),str):
            return dict(status="OPTIONAL_ENGINE_INVALID_OUTPUT",operational=False)
        return result | dict(operational=False)
    except subprocess.TimeoutExpired:
        return dict(status="OPTIONAL_ENGINE_TIMEOUT",operational=False)
    except (OSError,ValueError):
        return dict(status="OPTIONAL_ENGINE_UNAVAILABLE",operational=False)


def tradingview_candles(symbol, *, count=250):
    if not re.fullmatch(r"[A-Z0-9_]+:[A-Z0-9_.!/-]+",symbol):raise ValueError("Exchange-qualified TradingView symbol required")
    folder=ROOT/"integrations"/"tradingview"
    if not NODE.is_file() or not (folder/"node_modules"/"@mathieuc"/"tradingview").is_dir():
        return dict(status="TRADINGVIEW_BRIDGE_NOT_INSTALLED",execution_eligible=False)
    # Anonymous read only: no browser cookies or account sessions are collected.
    env={k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ("TOKEN","SECRET","PASSWORD","API_KEY"))}
    try:
        process=subprocess.run([str(NODE),"--max-old-space-size=96",str(folder/"query.mjs")],
            input=json.dumps(dict(symbol=symbol,count=min(1000,max(20,count)))),stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,text=True,encoding="utf-8",timeout=35,cwd=folder,env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=="win32" else 0)
        if process.returncode:
            raise ValueError("TradingView bridge failed")
        packet=json.loads(process.stdout,parse_constant=_reject_json_constant)
        return validate_tradingview(packet)
    except (subprocess.TimeoutExpired,OSError,ValueError,TypeError,KeyError):
        return dict(status="SOURCE_UNAVAILABLE",provider="TRADINGVIEW_COMMUNITY",execution_eligible=False)


def validate_tradingview(packet):
    from math import isfinite
    if not isinstance(packet,dict) or not isinstance(packet.get("status"),str):
        raise ValueError("Candle packet format")
    if packet.get("status")!="RESEARCH_DATA":return packet
    rows=packet.get("candles",[])
    if not 1<=len(rows)<=1000:raise ValueError("Candle count")
    previous=0
    for row in rows:
        values=[float(row[k]) for k in ("open","high","low","close")]
        stamp=float(row["time"])
        if not all(map(isfinite,values+[stamp])) or min(values)<=0 or stamp<=previous:
            raise ValueError("Candle time/price")
        if row["low"]>min(row["open"],row["close"]) or row["high"]<max(row["open"],row["close"]):
            raise ValueError("Candle range")
        previous=stamp
    return packet|dict(execution_eligible=False,realtime_verified=False,
        research_basis="SPLIT_ADJUSTED_COMMUNITY_DAILY_BARS_NOT_CERTIFIED_AS_TRADED")


def integration_capabilities():
    from finding_alphas.market_data.depth import coverage
    try:
        pro = version("vectorbtpro")
    except PackageNotFoundError:
        pro = None
    lean_launcher = os.getenv("ALPHAS_LEAN_LAUNCHER")
    lean_present = bool(lean_launcher and Path(lean_launcher).is_file()) or any(
        (ROOT/".runtime"/"lean").glob("Launcher/bin/**/QuantConnect.Lean.Launcher.dll"))
    return dict(gs_quant=dict(environment_present=INTEGRATION_PYTHON.is_file(),mode="ISOLATED_OFFLINE_ANALYTICS",
        license="Apache-2.0",remote="MARQUEE_ACCOUNT_AND_ENTITLEMENTS_REQUIRED"),
        tradingview=dict(installed=(ROOT/"integrations/tradingview/node_modules/@mathieuc/tradingview").is_dir(),
            mode="BOUNDED_COMMUNITY_RESEARCH_DATA",license="ISC",official=False,execution_eligible=False),
        finrl=dict(environment_present=INTEGRATION_PYTHON.is_file(),mode="ISOLATED_MANUAL_CPU_BENCHMARK",license="MIT",
            max_steps=2048,automatic_training=False,operational=False),depth=coverage(),
        execution_engines={
            "nautilus":dict(installed=NAUTILUS_PYTHON.is_file(),mode="ISOLATED_CLOSE_REPLAY"),
            "lean":dict(installed=lean_present,mode="PORTABLE_REPLAY_INPUT"),
            "vectorbt_pro":dict(installed=pro is not None,version=pro,
                                 mode="LICENSED_LOCAL_PACKAGE" if pro else "LICENSED_ACCESS_REQUIRED"),
        },
        resource_policy=dict(numeric_threads=1,node_memory_mb=96,max_assets=16,max_daily_observations=512,
            max_crypto_books_per_request=1,continuous_global_subscriptions=False))
