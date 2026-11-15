"""Local terminal API: bounded jobs, immutable snapshots and matching downloads."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from functools import wraps
import json
from pathlib import Path
import re
from threading import RLock, BoundedSemaphore
from uuid import uuid4

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from config.valuation import ValuationConfig
from valuation.serialization import dumps, jsonable
from validation.analysis_coverage import apply_coverage

router=APIRouter(prefix="/desk",tags=["Local terminal"])
ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/".cache"/"terminal"
POOL=ThreadPoolExecutor(max_workers=2,thread_name_prefix="terminal")
LOCK=RLock()
HEAVY_SLOTS=BoundedSemaphore(2)
JOBS={}
ID=re.compile(r"^[a-f0-9]{32}$")
TICKER=re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.^=:_-]{0,24}$")
XLSX="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def limited(function):
    """Bound synchronous numerical/export work as well as background jobs."""
    @wraps(function)
    def wrapped(*args,**kwargs):
        if not HEAVY_SLOTS.acquire(blocking=False):raise HTTPException(429,"Dos cálculos/exports están en curso; vuelve a intentarlo al terminar")
        try:return function(*args,**kwargs)
        finally:HEAVY_SLOTS.release()
    return wrapped


def timestamp():return datetime.now(timezone.utc).isoformat()


def symbol(value):
    value=value.strip().upper()
    if not TICKER.fullmatch(value):raise ValueError("Símbolo de mercado inválido")
    return value


class AnalysisRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    ticker:str
    years:int=Field(default=8,ge=2,le=15)
    erp:float|None=Field(default=None,ge=0,le=.5,strict=True)
    erp_country:str|None=Field(default=None,max_length=80)
    rf:float|None=Field(default=None,gt=-.1,le=.5)
    kd:float|None=Field(default=None,ge=0,le=1)
    simulations:int=Field(default=10000,ge=100,le=100000)
    seed:int=Field(default=42,ge=0,le=2**32-1)
    exit_multiple:float|None=Field(default=None,gt=0,le=100)
    verify_sec:bool=True
    refresh:bool=False
    simulation_method:str="auto"
    forecast_overrides:dict[str,float]|None=None
    @field_validator("ticker")
    @classmethod
    def check_ticker(cls,v):return symbol(v)
    @field_validator("simulation_method")
    @classmethod
    def check_method(cls,v):
        if v not in {"auto","normal","student_t","historical_bootstrap"}:raise ValueError("Distribución desconocida")
        return v


class MatrixRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    tickers:list[str]=Field(min_length=2,max_length=15)
    weights:list[float]|None=None
    days:int=Field(default=1260,ge=126,le=5040)
    rf:float=Field(default=.03,gt=-.1,le=.5)
    max_weight:float|None=Field(default=None,gt=0,le=1)
    base_currency:str=Field(default='EUR',pattern='^(EUR|LOCAL)$')
    @field_validator("tickers")
    @classmethod
    def check_tickers(cls,v):
        values=[symbol(t) for t in v]
        if len(values)!=len(set(values)):raise ValueError("Activos duplicados")
        return values


class WarrantRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    ticker:str=""
    contract:dict
    expiry:str|None=None
    expiry_time_utc:str=Field(default="16:30",pattern=r"^\d{2}:\d{2}$")
    spot:float|None=Field(default=None,gt=0)
    volatility:float|None=Field(default=None,gt=0,le=5)
    zero_rate:float=Field(default=.03,gt=-.5,le=1)
    dividend_yield:float=Field(default=0,ge=0,le=1)
    bid:float|None=Field(default=None,ge=0)
    ask:float|None=Field(default=None,ge=0)
    quantity:int=Field(default=1,ge=1,le=10000000)
    include_research:bool=False
    auto_fx:bool=False
    price_tick:float=Field(default=.001,gt=0,le=1000000)


def persist(result,kind,identifier=None):
    identifier=identifier or uuid4().hex
    if not ID.fullmatch(identifier):raise ValueError("Identificador inválido")
    payload=dict(id=identifier,kind=kind,created_at=timestamp(),result=jsonable(result))
    content=dumps(payload).encode("utf-8")
    digest=sha256(content).hexdigest()
    CACHE.mkdir(parents=True,exist_ok=True)
    temp=CACHE/(identifier+".tmp")
    temp.write_bytes(content);temp.replace(CACHE/(identifier+".json"))
    (CACHE/(identifier+".sha256")).write_text(digest,encoding="ascii")
    return identifier


def captured(identifier,kind=None):
    if not ID.fullmatch(identifier):raise HTTPException(404,"Análisis no encontrado")
    try:
        content=(CACHE/(identifier+".json")).read_bytes()
        checksum=(CACHE/(identifier+".sha256")).read_text(encoding="ascii").strip()
        if sha256(content).hexdigest()!=checksum:raise HTTPException(409,"El snapshot ha cambiado; integridad no verificada")
        payload=json.loads(content)
    except (OSError,ValueError) as exc:raise HTTPException(404,"Análisis no encontrado") from exc
    if kind and payload.get("kind")!=kind:raise HTTPException(404,"Tipo de análisis distinto")
    return payload


def _progress(identifier,value,message):
    with LOCK:
        JOBS[identifier].update(progress=value,message=message,updated_at=timestamp())


def _equity_job(identifier,request):
    try:
        _progress(identifier,.05,"Conectando Yahoo y Financial Hub; comprobando identidad y divisa")
        from data.research_service import company_context
        from valuation.pipeline import analyze
        cfg=ValuationConfig(equity_risk_premium=request.erp if request.erp is not None else .02,simulations=request.simulations,
                            seed=request.seed,exit_multiple=request.exit_multiple)
        ctx=company_context(request.ticker,cfg,risk_free_rate=request.rf,cost_of_debt=request.kd,
            years=request.years,verify_sec=request.verify_sec,refresh=request.refresh,
            simulation_method=request.simulation_method,forecast_overrides=request.forecast_overrides,erp_mode='documented' if request.erp is None else 'manual',erp_country=request.erp_country)
        _progress(identifier,.25,"Añadiendo perfil, referencia sectorial y contexto macro oficial fechado")
        from data.research_context import build_research_context
        try:ctx.data["research_context"]=build_research_context(ctx.data)
        except Exception as exc:
            ctx.data["research_context"]=dict(status="UNAVAILABLE",reason=type(exc).__name__)
            ctx.data.setdefault("input_warnings",[]).append("El contexto sectorial/macro no está disponible; no se han inventado datos ni alterado el modelo financiero.")
        _progress(identifier,.35,"Valorando capas y ejecutando comprobaciones matemáticas")
        result=analyze(ctx)
        from valuation.explanation import build_valuation_explanation
        result["valuation_explanation"]=build_valuation_explanation(result)
        _progress(identifier,.8,"Contrastando riesgo histórico y escenarios de mercado")
        from financial_core.market_statistics import market_statistics
        data=result["snapshot"]["data"]
        try:quant=market_statistics(data.get("price_history",[]),spot=result["price"],rf=ctx.assumptions.rf,seed=request.seed)
        except ValueError as exc:quant=dict(status="UNAVAILABLE",reason=str(exc))
        result.update(id=identifier,quant=quant,data=data,name=ctx.assumptions.company,analysis_request=request.model_dump())
        apply_coverage(result)
        from reports.research_brief import build_report_readiness
        result["report_readiness"]=build_report_readiness(result)
        formats=["excel","json"]
        if result["status"]=="COMPLETE":
            formats.extend(["pdf","appendix"])
            metrics=result.get("layers",{}).get("2",{}).get("metrics",{})
            if metrics.get("scenarios") or metrics.get("residual_income"):formats.extend(["geogebra2d","geogebra3d"])
        result["downloads"]={k:f"/desk/analyses/{identifier}/{k}" for k in formats}
        persist(result,"equity",identifier)
        _progress(identifier,1,result["coverage"]["summary"])
        with LOCK:JOBS[identifier].update(status="complete",result_url=f"/desk/analyses/{identifier}")
    except (ValueError,KeyError) as exc:
        # Preserve usable observations even when required valuation inputs are absent.
        try:
            from data.company_data import load_company_data
            snap=load_company_data(request.ticker)
            data=snap.data
            if not data or not data.get("price"):raise ValueError("Sin datos")
            from financial_core.market_statistics import market_statistics
            try:q=market_statistics(data.get("price_history",[]),spot=data.get("price"),rf=.03 if request.rf is None else request.rf,seed=request.seed)
            except ValueError as qe:q=dict(status="UNAVAILABLE",reason=str(qe))
            result=dict(id=identifier,status="PARTIAL",ticker=request.ticker,name=data.get("name"),price=data.get("price"),currency=data.get("currency"),
                generated_at=timestamp(),reason=str(exc),data=data,quant=q,layers={},nodes=[],checkpoints=[],
                final=dict(status="INCOMPLETE_DATA",rating="UNRATED",target_price=None,upside=None),
                snapshot=dict(data=data),sources=data.get("sources",[]),
                downloads={k:f"/desk/analyses/{identifier}/{k}" for k in ("excel","json")})
            apply_coverage(result)
            result["reason"]=str(exc)
            result["coverage"]["summary"]="Datos disponibles; valoración no emitida: "+str(exc)
            persist(result,"equity",identifier)
            with LOCK:JOBS[identifier].update(status="complete",progress=1,message="Datos disponibles; valoración no emitida: "+str(exc),result_url=f"/desk/analyses/{identifier}")
        except Exception:
            with LOCK:JOBS[identifier].update(status="error",message=str(exc),error=str(exc))
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("terminal_job_error id=%s",identifier)
        with LOCK:JOBS[identifier].update(status="error",message="El análisis no pudo completarse",error=type(exc).__name__+": "+str(exc))


@router.post("/analyses",status_code=202)
def new_analysis(request:AnalysisRequest):
    with LOCK:
        if sum(j["status"] in {"queued","running"} for j in JOBS.values())>=8:raise HTTPException(429,"Hay ocho análisis en curso. Espera a que terminen.")
        identifier=uuid4().hex
        JOBS[identifier]=dict(id=identifier,status="running",progress=0,message="Preparando análisis",ticker=request.ticker,created_at=timestamp())
        if len(JOBS)>200:
            for old in list(JOBS):
                if old!=identifier and JOBS[old]["status"] in {"complete","error"}:del JOBS[old];break
    POOL.submit(_equity_job,identifier,request)
    return dict(id=identifier,status="running")


@router.get("/jobs/{identifier}")
def job(identifier:str):
    with LOCK:
        if identifier not in JOBS:raise HTTPException(404,"Trabajo no encontrado")
        return dict(JOBS[identifier])


@router.get("/analyses/{identifier}")
def analysis(identifier:str):
    result=captured(identifier,"equity")["result"]
    from reports.research_brief import build_report_readiness
    if legacy_financial_model(result):
        result["legacy_calculation"]=True
        result["reason"]="Análisis anterior a la normalización de FCFF terminal y NOL Monte Carlo. Recalcula para emitir una valoración con el motor actual."
        result["downloads"]={k:f"/desk/analyses/{identifier}/{k}" for k in ("excel","json","appendix")}
        result["coverage"]=dict(result.get("coverage",{}),status="INCOMPLETE",analysis_status="LEGACY_RECALCULATION_REQUIRED",summary=result["reason"])
        result["final"]=dict(result.get("final",{}),status="LEGACY_RECALCULATION_REQUIRED",rating="UNRATED",target_price=None,upside=None,actionable=False)
    result["report_readiness"]=build_report_readiness(result)
    from financial_core.sector_policy import sector_policy
    result["sector_policy"]=sector_policy(result)
    from financial_core.business_quality import build_business_quality
    result['business_quality']=build_business_quality(result)
    from financial_core.company_facts import build_company_facts,apply_investment_gate
    result['financial_facts']=build_company_facts(result)
    apply_investment_gate(result)
    return result


def legacy_financial_model(result):
    base=result.get("layers",{}).get("2",{}).get("metrics",{}).get("scenarios",{}).get("base")
    return bool(base) and base.get("terminal_fcff") is None


@router.post("/analyses/{identifier}/review",status_code=202)
def local_review(identifier:str):
    result=captured(identifier,"equity")["result"]
    if legacy_financial_model(result):raise HTTPException(409,"Recalcula el análisis con el motor actual antes de pedir su revisión")
    if result.get("status") in {"PARTIAL","BLOCKED"}:raise HTTPException(422,"Se necesita valoración completa sin bloqueos para revisar evidencia")
    with LOCK:
        if sum(j["status"] in {"queued","running"} for j in JOBS.values())>=8:raise HTTPException(429,"Cola de análisis completa")
        new_id=uuid4().hex
        JOBS[new_id]=dict(id=new_id,status="running",progress=.1,message="Revisión con modelo local; puede tardar varios minutos",created_at=timestamp(),ticker=result["ticker"])
    def review_job():
        try:
            from subjectivity.analyst_bot import generate_review
            result["analyst_review"]=generate_review(result)
            result["parent_analysis_id"]=identifier;result["id"]=new_id
            result["downloads"]={k:f"/desk/analyses/{new_id}/{k}" for k in ("excel","json","pdf","appendix","geogebra2d","geogebra3d")}
            persist(result,"equity",new_id)
            with LOCK:JOBS[new_id].update(status="complete",progress=1,message="Revisión terminada; comprobar estado y citas",result_url=f"/desk/analyses/{new_id}")
        except Exception as exc:
            with LOCK:JOBS[new_id].update(status="error",error=str(exc),message="No se ha emitido una opinión válida")
    POOL.submit(review_job)
    return dict(id=new_id,status="running")


@router.get("/history")
def history():
    items=[]
    for path in sorted(CACHE.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:100]:
        try:
            payload=captured(path.stem)
            if payload["kind"]!="equity":continue
            r=payload["result"]
            items.append(dict(id=payload["id"],ticker=r["ticker"],name=r.get("name"),price=r.get("price"),
                fair_value=r.get("final",{}).get("target_price"),currency=r.get("currency"),created_at=payload["created_at"],status=r.get("status")))
        except HTTPException:continue
    return dict(items=items)


@router.get("/search")
def search(q:str=Query(min_length=1,max_length=80)):
    from data.hub_api import HubMarketClient
    try:return dict(items=HubMarketClient().search(q))
    except (ValueError,KeyError,OSError) as exc:return dict(items=[],status="UNAVAILABLE",reason=str(exc))


@router.get("/markets")
def markets(refresh:bool=False):
    from data.financial_hub import FinancialHubClient
    return FinancialHubClient().home(refresh=refresh)


def download(content,name,media_type):
    return Response(content,media_type=media_type,headers={"Content-Disposition":f'attachment; filename="{name}"',"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})


@router.get("/analyses/{identifier}/{format}")
@limited
def equity_download(identifier:str,format:str):
    result=captured(identifier,"equity")["result"];stem=symbol(result["ticker"])+"_"+identifier[:8]
    if format=="json":return download(dumps(result).encode(),stem+".json","application/json")
    # Re-derive the evidence gate for exports without mutating the saved snapshot.
    result=analysis(identifier)
    if format=="excel":
        if result.get("status") in {"PARTIAL","BLOCKED"} or legacy_financial_model(result):
            from reports.quant_workbook import build_data_workbook
            if legacy_financial_model(result):result.update(status="LEGACY_RECALCULATION_REQUIRED",reason="Datos del snapshot anterior; recalcula el modelo con el motor actual antes de emitir valoración.")
            content=build_data_workbook(result)
        else:
            from reports.company_workbook import build_company_workbook
            content=build_company_workbook(result)
        return download(content,stem+".xlsx",XLSX)
    if format=="appendix":
        from reports.pdf_report import build_financial_appendix
        return download(build_financial_appendix(result),stem+"_anexo.pdf","application/pdf")
    if legacy_financial_model(result):raise HTTPException(409,"El modelo guardado usa fórmulas anteriores. Recalcula desde la acción; JSON y datos originales siguen disponibles.")
    if result.get("status") in {"PARTIAL","BLOCKED"}:raise HTTPException(422,"Valoración incompleta o bloqueada: descarga los datos y controles Excel/JSON")
    if format=="pdf":
        from reports.pdf_report import build_layer_report
        return download(build_layer_report(result),stem+".pdf","application/pdf")
    if format in {"geogebra2d","geogebra3d"}:
        from reports.geogebra_export import build_geogebra
        return download(build_geogebra(result,2 if format.endswith("2d") else 3),stem+"_"+format+".ggb","application/vnd.geogebra.file")
    raise HTTPException(404,"Formato no disponible")


@router.post("/matrix")
@limited
def matrix(request:MatrixRequest):
    from data.company_data import load_company_data
    from financial_core.matrix_analytics import evaluate_matrix
    with ThreadPoolExecutor(max_workers=3) as pool:
        snaps=list(pool.map(load_company_data,request.tickers))
    histories={t:s.data.get("price_history",[]) for t,s in zip(request.tickers,snaps)}
    currencies={t:s.data.get("currency") for t,s in zip(request.tickers,snaps)}
    missing=[dict(ticker=t,status=s.status,reason='No usable dated price history') for t,s in zip(request.tickers,snaps) if not s.data.get('price_history')]
    if missing:raise HTTPException(422,detail=dict(message='Faltan historicos para estos instrumentos; revisa empresa y bolsa',assets=missing))
    from financial_core.market_statistics import clean_history
    issues=[]
    for ticker,history in histories.items():
        frame=clean_history(history).tail(request.days+1)
        moves=frame.close.pct_change(fill_method=None)
        jumps=frame.loc[moves.abs()>.5]
        if len(jumps):issues.append(ticker+': saltos >50% en '+', '.join(jumps.date.dt.strftime('%Y-%m-%d')))
        if len(frame)-1<max(126,10*len(request.tickers)):
            issues.append(ticker+': solo '+str(len(frame)-1)+' retornos; insuficiente para '+str(len(request.tickers))+' activos')
    if issues:raise HTTPException(422,detail='Revisa identidad, ajustes e historial antes de agregar. No se elimina ni renormaliza ningun peso. '+'; '.join(issues))
    fx_metadata=None
    if request.base_currency=='EUR':
        import requests
        from data.portfolio_fx import convert_to_eur
        try:histories,currencies,fx_metadata=convert_to_eur(histories,currencies)
        except (ValueError,requests.RequestException) as exc:
            raise HTTPException(422,detail='No se puede convertir la cartera a EUR con FX observado: '+str(exc)) from exc
    result=evaluate_matrix(histories,request.weights,currencies=currencies,days=request.days,rf=request.rf,max_weight=request.max_weight)
    result['fx_conversion']=fx_metadata
    result["sources"]={t:s.data.get("history_metadata",{}) for t,s in zip(request.tickers,snaps)}
    result["asset_metrics"]={t:dict(currency=s.data.get("currency"),price=s.data.get("price"),company=s.data.get("company"),
        sector=s.data.get("fundamentals",{}).get("sector"),fiscal_period=s.data.get("fundamentals",{}).get("fiscal_period"),
        fundamentals=s.data.get("fundamentals",{})) for t,s in zip(request.tickers,snaps)}
    identifier=uuid4().hex;result["id"]=identifier
    result["downloads"]={k:f"/desk/matrices/{identifier}/{k}" for k in ("excel","json","geogebra2d")}
    if len(request.tickers)>=3:result["downloads"]["geogebra3d"]=f"/desk/matrices/{identifier}/geogebra3d"
    result["downloads"]["comparisons2d"]=f"/desk/matrices/{identifier}/comparisons2d"
    if len(request.tickers)>=3:result["downloads"]["comparisons3d"]=f"/desk/matrices/{identifier}/comparisons3d"
    from math import comb
    result["combination_counts"]=dict(pairs=comb(len(request.tickers),2),triples=comb(len(request.tickers),3) if len(request.tickers)>=3 else 0)
    persist(result,"matrix",identifier)
    return jsonable(result)


@router.post('/matrix/resolve')
def matrix_resolve(request:MatrixRequest):
    from data.symbol_resolution import resolve_symbols
    return dict(items=resolve_symbols(request.tickers))


@router.get("/matrices/{identifier}/{format}")
@limited
def matrix_download(identifier:str,format:str):
    result=captured(identifier,"matrix")["result"]
    if format=="json":return download(dumps(result).encode(),"Matrices_"+identifier[:8]+".json","application/json")
    if format=="excel":
        from reports.quant_workbook import build_matrix_workbook
        return download(build_matrix_workbook(result),"Matrices_"+identifier[:8]+".xlsx",XLSX)
    if format in {"geogebra2d","geogebra3d"}:
        from reports.geogebra_export import build_matrix_geogebra
        return download(build_matrix_geogebra(result,2 if format.endswith("2d") else 3),"Matrices_"+identifier[:8]+"_"+format+".ggb","application/vnd.geogebra.file")
    if format in {"comparisons2d","comparisons3d"}:
        from reports.comparison_bundle import build_comparison_bundle
        return download(build_comparison_bundle(result,2 if format.endswith("2d") else 3),"Comparaciones_"+identifier[:8]+"_"+format+".zip","application/zip")
    raise HTTPException(404,"Formato no disponible")


@router.get("/matrix-view/{identifier}")
@limited
def matrix_view(identifier:str,indices:str):
    result=captured(identifier,"matrix")["result"]
    try:chosen=tuple(int(v) for v in indices.split(","))
    except ValueError as exc:raise HTTPException(422,"Índices numéricos requeridos") from exc
    if len(chosen) not in (2,3) or len(set(chosen))!=len(chosen) or min(chosen)<0 or max(chosen)>=len(result["tickers"]):
        raise HTTPException(422,"Selecciona una pareja o trío de activos distintos")
    from reports.comparison_bundle import comparison_figure
    return json.loads(comparison_figure(result,chosen).to_json())


@router.post("/warrants")
@limited
def warrant(request:WarrantRequest):
    from financial_core.warrants import WarrantContract
    from data.warrant_service import analyze_warrant
    contract=dict(request.contract);fx_observation=None
    if request.auto_fx:
        fx_observation=fx_reference(contract.get("underlying_currency","EUR"),contract.get("settlement_currency","EUR"))
        contract["settlement_per_underlying_fx"]=fx_observation["rate"]
    if request.expiry:
        try:
            expiry=datetime.strptime(request.expiry+" "+request.expiry_time_utc,"%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except ValueError as exc:raise HTTPException(422,"Vencimiento YYYY-MM-DD y hora UTC HH:MM válidos requeridos") from exc
        contract["time_years"]=(expiry-datetime.now(timezone.utc)).total_seconds()/(365*86400)
    try:contract=WarrantContract(**contract)
    except (TypeError,ValueError) as exc:raise HTTPException(422,str(exc)) from exc
    if contract.time_years>30:raise HTTPException(422,"Plazo máximo de cálculo 30 años")
    spot=request.spot;vol=request.volatility;observation={};history=[]
    if request.ticker:
        from data.company_data import load_company_data
        snap=load_company_data(symbol(request.ticker))
        data=snap.data
        history=data.get("price_history",[])
        if data.get("currency")!=contract.underlying_currency:raise HTTPException(422,"Divisa del contrato distinta de la cotización del subyacente")
        observation=dict(quote_metadata=data.get("quote_metadata",{}),status=snap.status,source=snap.source,observed_at=snap.observed_at,history_metadata=data.get("history_metadata",{}))
        if spot is None:spot=data.get("price")
        if vol is None:
            from financial_core.market_statistics import market_statistics
            q=market_statistics(data.get("price_history",[]),paths=100)
            if q["status"]!="OK":raise HTTPException(422,"No se estima volatilidad: "+q.get("reason",q["status"]))
            vol=q["metrics"]["annualized_volatility"]
            observation["volatility_basis"]="Historical annualized log volatility; not implied volatility"
            observation["volatility_window"]=[q["metrics"]["start"],q["metrics"]["end"]]
    if spot is None or vol is None:raise HTTPException(422,"Indica spot/volatilidad o un ticker con historial válido")
    result=analyze_warrant(contract,spot=spot,volatility=vol,zero_rate=request.zero_rate,dividend_yield=request.dividend_yield,
        bid=request.bid,ask=request.ask,quantity=request.quantity,underlying_ticker=request.ticker,underlying_observation=observation)
    # A fast expiry payoff surface is exact for both exercise styles. Pre-expiry
    # prices and Greeks remain those of the validated specialized contract engine.
    grid=np.linspace(max(.01,spot*.3),spot*1.8,101)
    scale=contract.settlement_per_underlying_fx/contract.parity
    sign=1 if contract.kind=="call" else -1
    premium=request.ask if request.ask is not None else result["result"]["theoretical_price"]
    result["payoff"]=dict(spot=grid.tolist(),payoff_per_warrant=(np.maximum(sign*(grid-contract.strike),0)*scale).tolist(),
        pnl_position=((np.maximum(sign*(grid-contract.strike),0)*scale-premium)*request.quantity).tolist(),
        entry_basis="ask" if request.ask is not None else "theoretical premium assumption",expiry=request.expiry,expiry_time_utc=request.expiry_time_utc if request.expiry else None,
        time_convention="ACT/365F; expiry clock "+request.expiry_time_utc+" UTC supplied as contract assumption; verify issuer terms" if request.expiry else "Manual year fraction; no expiry clock supplied")
    if request.include_research:
        from data.derivatives_research import build_derivatives_research
        result["research"]=build_derivatives_research(result,history=history)
        delta=abs(result["result"].get("delta_per_warrant",0))
        result["research"]["tick_analytics"]=dict(warrant_tick=request.price_tick,position_tick=request.price_tick*request.quantity,
            underlying_move_delta_approx=request.price_tick/delta if delta>1e-12 else None,
            definition="Tick supplied by analyst; delta-linear approximation, not an exact price step or issuer specification")
    result["fx_basis"]="ECB cross-rate, indicative spot conversion; not quanto pricing" if request.auto_fx else "Manual contract FX assumption"
    result["fx_observation"]=fx_observation
    identifier=uuid4().hex;result["id"]=identifier
    result["downloads"]={k:f"/desk/warrants/{identifier}/{k}" for k in ("excel","json")}
    persist(result,"warrant",identifier)
    return jsonable(result)


@router.get("/derivatives/underlying")
@limited
def derivative_underlying(ticker:str,options:bool=False,refresh:bool=False):
    from data.derivatives_research import underlying_research
    return jsonable(underlying_research(symbol(ticker),include_options=options,refresh=refresh))


@router.get("/derivatives/fx")
def fx_reference(underlying_currency:str,settlement_currency:str):
    a,b=underlying_currency.upper(),settlement_currency.upper()
    if not re.fullmatch(r"[A-Z]{3}",a) or not re.fullmatch(r"[A-Z]{3}",b):raise HTTPException(422,"Divisas ISO requeridas")
    if a==b:return dict(rate=1.,source="Same currency",date=timestamp()[:10])
    from data.free_sources import PublicDataClient
    client=PublicDataClient(timeout=8)
    try:
        ar=dict(currency_per_eur=1.,date=timestamp()[:10],source="EUR") if a=="EUR" else client.fx_eur(a)
        br=dict(currency_per_eur=1.,date=timestamp()[:10],source="EUR") if b=="EUR" else client.fx_eur(b)
    except Exception as exc:raise HTTPException(422,"No se obtuvo referencia FX; revisa las divisas o indica un FX contractual manual") from exc
    if not all(np.isfinite(row["currency_per_eur"]) and row["currency_per_eur"]>0 for row in (ar,br)):
        raise HTTPException(422,"La referencia FX no es positiva y finita")
    if ar["date"]!=br["date"] and a!="EUR" and b!="EUR":raise HTTPException(422,"Las observaciones FX tienen fechas distintas")
    dated=br if a=="EUR" else ar
    age=(datetime.now(timezone.utc).date()-datetime.fromisoformat(dated["date"]).date()).days
    if not 0<=age<=7:raise HTTPException(422,"Referencia FX no vigente; indica un FX contractual explícito")
    return dict(rate=br["currency_per_eur"]/ar["currency_per_eur"],source=[ar["source"],br["source"]],date=dated["date"],
                definition="Units of settlement currency per one unit of underlying currency; indicative spot conversion")


@router.get("/derivatives/contracts")
def derivative_contracts(ticker:str):
    ticker=symbol(ticker);items=[]
    for path in sorted(CACHE.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:200]:
        try:
            with path.open(encoding="utf-8") as f:head=f.read(256)
            if '"kind": "warrant"' not in head:continue
            payload=captured(path.stem,"warrant");row=payload["result"]
            if row.get("underlying_ticker")!=ticker:continue
            items.append(dict(id=payload["id"],created_at=payload["created_at"],contract=row["contract"],inputs=row["inputs"],result=row["result"]))
        except (HTTPException,OSError,ValueError):continue
    return dict(items=items,definition="Local saved analyses with user-supplied terms; not an issuer market catalogue")


@router.get("/warrants/{identifier}")
def saved_warrant(identifier:str):
    result=captured(identifier,"warrant")["result"]
    if result.get("pricing_model_version")!="vanilla-v2-controlled-american":
        result["legacy_calculation"]=True
        result["validation_status"]="RECALCULATE_REQUIRED"
        result["result"]["hedge_underlying_units"]=None
        result["downloads"]=dict(json=f"/desk/warrants/{identifier}/json")
    return result


@router.get("/warrants/{identifier}/{format}")
@limited
def warrant_download(identifier:str,format:str):
    result=captured(identifier,"warrant")["result"]
    if format=="json":return download(dumps(result).encode(),"Warrant_"+identifier[:8]+".json","application/json")
    if format=="excel":
        if result.get("pricing_model_version")!="vanilla-v2-controlled-american":raise HTTPException(409,"Revalora el contrato con el motor actual antes de descargar el Excel; el JSON original se conserva")
        from reports.warrant_workbook import build_warrant_workbook
        return download(build_warrant_workbook(result),"Warrant_"+identifier[:8]+".xlsx",XLSX)
    raise HTTPException(404,"Formato no disponible")


@router.get("/capabilities")
def capabilities():
    return dict(interface="terminal-2",version="2.0.0",features=["Búsqueda Financial Hub","Cuentas anuales Yahoo/Financial Hub con linaje por campo",
        "FCFF bear/base/bull, Gordon, múltiplo de salida explícito, DDM y Residual Income para financieras",
        "CAPM/WACC, riesgo histórico, VaR/ES y validación fuera de muestra","Simulación DCF separada de escenarios de precio",
        "Warrants vanilla europeos y americanos con controles","Covarianzas, correlaciones, PCA, contribuciones de riesgo y frontera long-only",
        "Excel, PDF, JSON y GeoGebra 2D/3D por snapshot"],
        limits=["Fuentes gratuitas pueden tener retrasos, ausencias y cambios de esquema; no es un feed Bloomberg licenciado.",
            "Seguridad local: escucha solo loopback, origen/host restringidos, snapshots con checksum y sin ejecución de órdenes.",
            "Los controles matemáticos no certifican los datos del emisor ni capacidad predictiva.",
            "No se valoran turbo/barrier/quanto/dilutive warrants con el modelo vanilla.",
            "No se agrega riesgo en distintas monedas sin series FX."])


@router.get("/audit-checklist")
def audit_checklist():
    path=ROOT/"docs"/"AUDITORIA_100_PUNTOS.md"
    if not path.exists():raise HTTPException(404,"La auditoría aún no está disponible")
    return download(path.read_bytes(),"Finding_Alphas_Auditoria_100.md","text/markdown; charset=utf-8")


@router.get("/audit-checklist/summary")
def audit_checklist_summary():
    path=ROOT/"docs"/"AUDITORIA_100_PUNTOS.md"
    if not path.exists():raise HTTPException(404,"La auditoría aún no está disponible")
    items=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        cells=[part.strip() for part in line.strip().strip("|").split("|")]
        if len(cells)==4 and cells[0].isdigit():
            items.append(dict(number=int(cells[0]),risk=cells[1],status=cells[2],evidence=cells[3].replace("`","")))
    if len(items)!=100 or {r["number"] for r in items}!=set(range(1,101)):
        raise HTTPException(503,"La matriz de auditoría no supera su control de integridad")
    counts={status:sum(row["status"]==status for row in items) for status in ("CORREGIDO","CUBIERTO","LIMITACION","NO_APLICA","REVISAR")}
    if sum(counts.values())!=100:raise HTTPException(503,"Estado de auditoría desconocido")
    return dict(items=items,counts=counts,total=100,definition="Catálogo de riesgos contrastado con el alcance actual; no son 100 fallos confirmados ni una certificación predictiva.")
