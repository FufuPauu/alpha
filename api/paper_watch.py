"""Bounded local research monitor. Produces analyses/alerts, never trade fills."""
import json
from pathlib import Path
from threading import Event,RLock,Thread
from datetime import datetime,timezone

PATH=Path(__file__).resolve().parents[1]/'.cache/manager/watch.json'
LOCK=RLock();STOP=Event();THREAD=None
STATE=dict(enabled=False,tickers=[],interval_seconds=1800,cycles=[],mode='RESEARCH_ALERTS_ONLY')

def status():
    with LOCK:return json.loads(json.dumps(dict(STATE,alive=bool(THREAD and THREAD.is_alive()),requirement='El servidor y el ordenador deben permanecer encendidos. No hay ejecución automática ni servicio en la nube.')))

def save():
    PATH.parent.mkdir(parents=True,exist_ok=True)
    temporary=PATH.with_suffix('.tmp');temporary.write_text(json.dumps(STATE),encoding='utf-8');temporary.replace(PATH)

def cycle(tickers):
    from api.desktop import new_analysis,AnalysisRequest,job,analysis
    rows=[]
    for ticker in tickers:
        if STOP.is_set():break
        try:
            submitted=new_analysis(AnalysisRequest(ticker=ticker,simulations=1000,refresh=True,verify_sec=False))
            for _ in range(240):
                observed=job(submitted['id'])
                if observed['status'] in {'complete','error'}:break
                if STOP.wait(1):return rows
            if observed['status']!='complete':raise ValueError('Análisis incompleto o tiempo de espera excedido')
            result=analysis(submitted['id']);policy=result['sector_policy']
            quality=result.get('business_quality',{})
            rows.append(dict(ticker=ticker,analysis_id=submitted['id'],status=result['status'],upside=result.get('final',{}).get('upside'),
                action='REVIEW',sector_missing=policy['missing'],quality_summary=quality.get('summary'),critical_pending=quality.get('summary',{}).get('critical_pending',[]),reason='Revisar fuentes, noticias y exposición antes de decidir. El monitor no convierte el upside en una orden.'))
        except Exception as exc:rows.append(dict(ticker=ticker,status='UNAVAILABLE',reason=str(exc),action='BLOCKED'))
    return rows

def run():
    while not STOP.is_set():
        with LOCK:tickers=list(STATE['tickers']);interval=STATE['interval_seconds']
        rows=cycle(tickers)
        with LOCK:
            STATE['cycles']=(STATE['cycles']+[dict(at=datetime.now(timezone.utc).isoformat(),items=rows)])[-30:];save()
        STOP.wait(interval)

def configure(enabled,tickers,interval):
    global THREAD
    from api.desktop import symbol
    clean=list(dict.fromkeys(symbol(t) for t in tickers))
    if not 900<=interval<=86400 or len(clean)>15 or enabled and not clean:raise ValueError('Entre 1 y 15 tickers, intervalo entre 15 minutos y 24 horas')
    with LOCK:
        if not enabled:STOP.set();STATE['enabled']=False;save();return status()
        if THREAD and THREAD.is_alive():
            if STOP.is_set():raise ValueError('El monitor se está deteniendo; espera antes de reactivarlo')
            STATE.update(tickers=clean,interval_seconds=interval);save();return status()
        STATE.update(enabled=True,tickers=clean,interval_seconds=interval);save();STOP.clear()
        THREAD=Thread(target=run,name='paper-research-watch',daemon=True);THREAD.start()
        return status()

def resume():
    import os
    if os.environ.get('PYTEST_CURRENT_TEST') or not PATH.exists():return
    try:
        stored=json.loads(PATH.read_text(encoding='utf-8'))
        if stored.get('enabled'):configure(True,stored['tickers'],stored['interval_seconds'])
    except (ValueError,KeyError,OSError):
        with LOCK:STATE['resume_error']='No se pudo restaurar la configuración; monitor desactivado'
