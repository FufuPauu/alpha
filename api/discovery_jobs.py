"""Bounded regional discovery jobs consume the canonical company analysis pipeline."""
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from uuid import uuid4
import time
from datetime import datetime,timezone
from api.desktop import persist,captured,new_analysis,AnalysisRequest,job,analysis
from data.company_discovery import discover,balanced_sample

POOL=ThreadPoolExecutor(max_workers=1,thread_name_prefix='company-discovery');LOCK=RLock();JOBS={}

def submit(pages,deep_count,rf_by_currency=None):
    with LOCK:
        if any(v['status']=='running' for v in JOBS.values()):raise ValueError('Hay una búsqueda en curso; espera a que termine')
        identifier=uuid4().hex
        JOBS[identifier]=dict(id=identifier,status='running',message='Preparando contexto macro antes del universo empresarial',progress=0,result=None,request=dict(pages=pages,deep_count=deep_count,rf_by_currency=rf_by_currency or {}))
        for old in list(JOBS)[:-9]:
            if JOBS[old]['status']!='running':del JOBS[old]
    POOL.submit(run,identifier,pages,deep_count,rf_by_currency or {});return dict(id=identifier,status='running')

def status(identifier):
    with LOCK:
        if identifier in JOBS:return dict(JOBS[identifier])
    return dict(id=identifier,status='complete',progress=1,result=captured(identifier,'discovery')['result'])

def latest():
    from api.desktop import CACHE
    from fastapi import HTTPException
    with LOCK:
        if JOBS:return dict(list(JOBS.values())[-1])
    for path in sorted(CACHE.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        try:return dict(id=path.stem,status='complete',progress=1,message='Búsqueda guardada restaurada',result=captured(path.stem,'discovery')['result'])
        except HTTPException:continue
    return dict(status='EMPTY',result=None)

def run(identifier,pages,deep_count,rf_by_currency):
    try:
        from data.research_context import build_research_context
        macro={};sequence=[]
        for region,currency in [('EUROPE','EUR'),('USA','USD')]:
            try:macro[region]=build_research_context(dict(currency=currency))['macro']
            except Exception as exc:macro[region]=dict(status='UNAVAILABLE',reason=str(exc))
        macro['EUROPE']['scope_note']='Referencia Eurozona; no sustituye macro de Reino Unido, Suiza o cada país del universo europeo.'
        macro['EMERGING']=dict(status='COUNTRY_RESEARCH_REQUIRED',reason='No existe un único régimen macro emergente; se necesita país, moneda y exposición de cada emisor.')
        sequence.append(dict(stage='MACRO_REFERENCE',at=datetime.now(timezone.utc).isoformat()))
        with LOCK:JOBS[identifier].update(message='Contexto macro consultado; descubriendo emisores y mercados',progress=.05)
        result=discover(pages=pages);result['deep_analyses']=[];result['macro_regions']=macro
        result['request']=dict(pages=pages,deep_count=deep_count,rf_by_currency=rf_by_currency)
        sequence.append(dict(stage='DISCOVERY',at=datetime.now(timezone.utc).isoformat()))
        result['research_sequence']=sequence
        result['research_sample']=balanced_sample(result['items'],deep_count) if deep_count else dict(items=[],quotas={},shortfall={})
        with LOCK:JOBS[identifier].update(progress=.15,result=result,message='Universo descargado; analizando cuentas con el núcleo compartido')
        selected=result['research_sample']['items']
        for i,candidate in enumerate(selected):
            record=dict(ticker=candidate['ticker'],region=candidate['region'])
            try:
                submitted=new_analysis(AnalysisRequest(ticker=candidate['ticker'],simulations=1000,verify_sec=False,rf=rf_by_currency.get(candidate['currency'])))
                deadline=time.monotonic()+240
                while time.monotonic()<deadline:
                    observed=job(submitted['id'])
                    if observed['status'] in {'complete','error'}:break
                    time.sleep(.25)
                if observed['status']!='complete':raise ValueError('Análisis no terminado: '+str(observed.get('message')))
                full=analysis(submitted['id']);quality=full['business_quality']
                record.update(analysis_id=submitted['id'],status=full['status'],quality_summary=quality['summary'],decision=quality['decision'],reason=full.get('reason'),pdf=full.get('downloads',{}).get('pdf'),excel=full.get('downloads',{}).get('excel'))
                record['validation_layers']=dict(company=quality['decision'],sector=full['sector_policy']['decision_status'],micro_region='REQUIRES_LOCAL_EVIDENCE',theme_niche='REQUIRES_SPECIFIC_EVIDENCE')
            except Exception as exc:record.update(status='UNAVAILABLE',reason=str(exc),decision='RESEARCH_ONLY')
            result['deep_analyses'].append(record)
            with LOCK:JOBS[identifier].update(progress=.15+.8*(i+1)/max(1,len(selected)),message='Analizados '+str(i+1)+' / '+str(len(selected)))
        result['decision']='RESEARCH_ONLY';result['allocation_shortfall']='No se asigna capital por completar cuotas ni por un prefiltro positivo. Revisar criterios críticos y fuentes.'
        sequence.append(dict(stage='BUSINESS_SECTOR_THEME_REVIEW',at=datetime.now(timezone.utc).isoformat()))
        persist(result,'discovery',identifier)
        with LOCK:JOBS[identifier].update(status='complete',progress=1,message='Búsqueda finalizada con cobertura y carencias declaradas',result=result)
    except Exception as exc:
        with LOCK:JOBS[identifier].update(status='error',message=str(exc),error=type(exc).__name__)
