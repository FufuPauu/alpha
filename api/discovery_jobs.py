"""Progressive company research through the canonical equity pipeline (two workers)."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from threading import RLock
from uuid import uuid4
import time
from datetime import datetime, timezone
from copy import deepcopy
from api.desktop import persist, captured, new_analysis, AnalysisRequest, job, analysis
from data.company_discovery import discover
from financial_core.company_screening import research_queue, evaluate_analysis, select_shortlist, SCREEN_VERSION

POOL=ThreadPoolExecutor(max_workers=1,thread_name_prefix='company-discovery');LOCK=RLock();JOBS={}

def progress_snapshot(result):
    # Do not repeatedly deep-copy tens of thousands of listings for every poll/fill.
    view=dict(result)
    view['universe_total']=len(result.get('items',[]))
    view['items']=result.get('items',[])[:200]
    view['progress_universe_truncated']=view['universe_total']>200
    return deepcopy(view)


def submit(pages,deep_count,rf_by_currency=None,*,research_budget=30,simulations=5000,filters=None,reuse_recent=True,restart_universe=True,erp=None,verify_sec=True):
    request=dict(pages=pages,deep_count=deep_count,rf_by_currency=rf_by_currency or {},
                 research_budget=research_budget,simulations=simulations,filters=filters or {},reuse_recent=reuse_recent,restart_universe=restart_universe,erp=erp,verify_sec=verify_sec)
    with LOCK:
        if any(v['status']=='running' for v in JOBS.values()):raise ValueError('Hay una búsqueda en curso; espera a que termine')
        identifier=uuid4().hex
        JOBS[identifier]=dict(id=identifier,status='running',message='Preparando macro y búsqueda por sectores',progress=0,result=None,request=request)
        for old in list(JOBS)[:-9]:
            if JOBS[old]['status']!='running':del JOBS[old]
    POOL.submit(run,identifier,request);return dict(id=identifier,status='running')


def status(identifier):
    with LOCK:
        if identifier in JOBS:return deepcopy(JOBS[identifier])
    return dict(id=identifier,status='complete',progress=1,result=captured(identifier,'discovery')['result'])


def latest():
    from api.desktop import CACHE
    from fastapi import HTTPException
    with LOCK:
        if JOBS:return deepcopy(list(JOBS.values())[-1])
    for path in sorted(CACHE.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        try:return dict(id=path.stem,status='complete',progress=1,message='Búsqueda guardada restaurada',result=captured(path.stem,'discovery')['result'])
        except HTTPException:continue
    return dict(status='EMPTY',result=None)


def recent_analyses(enabled):
    """Same-code, same-day snapshots only; provider caches remain independent."""
    if not enabled:return {}
    from api.desktop import CACHE,legacy_financial_model
    from valuation.pipeline import code_fingerprint
    from fastapi import HTTPException
    fingerprint=code_fingerprint();found={};now=datetime.now(timezone.utc)
    for path in sorted(CACHE.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        if time.time()-path.stat().st_mtime>6*3600:continue
        try:
            r=captured(path.stem,'equity')['result']
            generated=datetime.fromisoformat(r['generated_at'])
            if not 0<=(now-generated).total_seconds()<=6*3600:continue
            if generated.date()!=now.date() or r.get('parent_analysis_id'):continue
            if r.get('status')!='COMPLETE' or legacy_financial_model(r):continue
            if r.get('reproducibility',{}).get('code_sha256')!=fingerprint:continue
            found.setdefault(r['ticker'],[]).append(r['id'])
        except (HTTPException,ValueError,KeyError,TypeError):continue
    return found


def research_candidate(candidate,request,cache):
    started=time.monotonic();rf=request['rf_by_currency'].get(candidate['currency']);reused=False
    try:
        analysis_request=AnalysisRequest(ticker=candidate['ticker'],simulations=request['simulations'],verify_sec=request.get('verify_sec',False),rf=rf,erp=request.get('erp'),erp_country=None if candidate.get('country_basis')=='LISTING_MARKET_NOT_VERIFIED_DOMICILE' else candidate.get('country'))
        full=None
        for identifier in cache.get(candidate['ticker'],[]):
            previous=analysis(identifier);snapshot=previous.get('snapshot',{});cfg=snapshot.get('config',{})
            if previous.get('currency')!=candidate['currency']:continue
            if cfg.get('simulations',0)<request['simulations']:continue
            if cfg.get('seed')!=42:continue
            assumptions=snapshot.get('assumptions',{})
            if rf is not None and abs(assumptions.get('rf',-100)-rf)>1e-12:continue
            if previous.get('analysis_request')!=analysis_request.model_dump():continue
            full=previous;reused=True;break
        if full is None:
            submitted=new_analysis(analysis_request)
            deadline=time.monotonic()+240;observed={}
            while time.monotonic()<deadline:
                observed=job(submitted['id'])
                if observed['status'] in {'complete','error'}:break
                time.sleep(.25)
            if observed.get('status')!='complete':raise ValueError('Análisis no terminado: '+str(observed.get('message')))
            full=analysis(submitted['id'])
        if candidate.get('country_basis')=='LISTING_MARKET_NOT_VERIFIED_DOMICILE':
            from data.equity_premium import ALIASES
            from data.company_discovery import COUNTRIES
            data=full.get('data') or full.get('snapshot',{}).get('data',{})
            country=data.get('issuer_country_code') or data.get('company_profile',{}).get('country')
            iso=next((code for code,name in ALIASES.items() if str(country).casefold() in {code.casefold(),name.casefold()}),None)
            region=next((r for r,countries in COUNTRIES.items() if iso in countries),None)
            candidate=dict(candidate,listing_country=candidate.get('country'),country=iso,region=region or candidate['region'],
                country_basis='VERIFIED_PROFILE_DOMICILE' if region else 'DOMICILE_UNVERIFIED')
        record=evaluate_analysis(candidate,full,request['filters'])
        record.update(cache_reused=reused,elapsed_seconds=round(time.monotonic()-started,3))
        return record
    except Exception as exc:
        return dict(ticker=candidate['ticker'],name=candidate.get('name'),region=candidate['region'],
            sector=candidate.get('sector'),status='UNAVAILABLE',reason=str(exc),decision='RESEARCH_ONLY',
            quantitative_eligible=False,screening_status='UNAVAILABLE',filter_failures=['ANALYSIS_UNAVAILABLE'],
            rank_score=0,cache_reused=False,elapsed_seconds=round(time.monotonic()-started,3))


def execute_research(result,request,*,researcher=research_candidate,cache=None,notify=None):
    """Replace unavailable/unqualified candidates up to a distinct, bounded budget."""
    queue=result['research_sample']['items'];records=result['deep_analyses'];cursor=0
    def update():
        from collections import Counter
        result['filter_diagnostics']=dict(
            annual_exclusions=dict(Counter(reason for row in records for reason in row.get('filter_failures',[]))),
            prefilter_exclusions=dict(Counter(reason for row in result['items'] for reason in row.get('filter_failures',[]))),
            pending_prefilter=sum(bool(row.get('prefilter_pending')) for row in result['items']),
            definition='Exclusions overlap; missing data is distinct from measured failure. No thresholds relaxed.')
        result['ranked_analyses']=sorted(records,key=lambda r:(not r.get('quantitative_eligible'),-r.get('rank_score',0),r['ticker']))
        result['shortlist']=select_shortlist(records,request['deep_count'])
        result['funnel']=dict(discovered=len(result['items']),prefilter_passed=result['prescreen']['eligible_count'],
            currency_ready=result['prescreen']['eligible_count']-len(result['research_sample']['blocked_currency']),
            queued=len(queue),attempted=len(records),valued=sum(r.get('status')=='COMPLETE' for r in records),
            quantitative_passed=sum(bool(r.get('quantitative_eligible')) for r in records),
            finalists=len(result['shortlist']['items']),cache_reused=sum(bool(r.get('cache_reused')) for r in records),
            excluded_currency=len(result['research_sample']['blocked_currency']))
        if notify:notify()
    update()
    if not request['deep_count']:
        result['stop_reason']='PREFILTER_ONLY';return
    with ThreadPoolExecutor(max_workers=2,thread_name_prefix='deep-research') as pool:
        active={}
        while active or cursor<len(queue):
            enough=len(result['shortlist']['items'])>=request['deep_count']
            while not enough and len(active)<2 and cursor<len(queue):
                candidate=queue[cursor];cursor+=1
                active[pool.submit(researcher,candidate,request,cache or {})]=candidate
            if not active:break
            done,_=wait(active,timeout=1,return_when=FIRST_COMPLETED)
            for future in done:
                active.pop(future);records.append(future.result());update()
    result['stop_reason']='TARGET_REACHED' if len(result['shortlist']['items'])>=request['deep_count'] else 'RESEARCH_BUDGET_OR_AVAILABLE_UNIVERSE_EXHAUSTED'


def run(identifier,request):
    try:
        from data.research_context import build_research_context
        macro={};sequence=[]
        for region,currency in [('EUROPE','EUR'),('USA','USD')]:
            try:macro[region]=build_research_context(dict(currency=currency))['macro']
            except Exception as exc:macro[region]=dict(status='UNAVAILABLE',reason=str(exc))
        macro['EUROPE']['scope_note']='Referencia Eurozona; no sustituye macro de Reino Unido, Suiza o cada país.'
        macro['EMERGING']=dict(status='COUNTRY_RESEARCH_REQUIRED',reason='Se requiere país, moneda y exposición de cada emisor.')
        sequence.append(dict(stage='MACRO_REFERENCE',at=datetime.now(timezone.utc).isoformat()))
        with LOCK:JOBS[identifier].update(message='Descubriendo grandes, medianas y pequeñas por región',progress=.05)
        result=discover(pages=request['pages'],filters=request['filters'],refresh=request.get('restart_universe',False))
        result.update(deep_analyses=[],macro_regions=macro,request=request,screen_version=SCREEN_VERSION)
        sequence.append(dict(stage='SECTOR_RELATIVE_PRESCREEN',at=datetime.now(timezone.utc).isoformat()))
        result['research_sequence']=sequence
        from pathlib import Path
        import json
        visits_path=Path('.cache/manager/research_visits.json')
        try:visits=json.loads(visits_path.read_text(encoding='utf8'))
        except (OSError,ValueError):visits={}
        from data.research_identity import apply_visits,record_visit
        apply_visits(result['items'],visits);universe_by_ticker={r['ticker']:r for r in result['items']}
        result['research_sample']=research_queue(result['items'],request['research_budget'] if request['deep_count'] else 0,request['rf_by_currency'])
        with LOCK:JOBS[identifier].update(progress=.15,result=progress_snapshot(result),message='Prefiltro completo; valorando y reemplazando candidatas insuficientes')
        recorded_visits=set()
        def notify():
            for row in result['deep_analyses']:
                if row['ticker'] not in recorded_visits:
                    record_visit(visits,universe_by_ticker.get(row['ticker'],row));recorded_visits.add(row['ticker'])
            import os
            if not os.environ.get('PYTEST_CURRENT_TEST'):
                visits_path.parent.mkdir(parents=True,exist_ok=True)
                temporary=visits_path.with_suffix('.tmp');temporary.write_text(json.dumps(visits),encoding='utf8');temporary.replace(visits_path)
            count=len(result['deep_analyses']);total=len(result['research_sample']['items'])
            with LOCK:JOBS[identifier].update(progress=.15+.8*count/max(total,1),
                result=progress_snapshot(result),
                message=f"{count}/{total} investigaciones · {result['funnel']['valued']} valoradas · {result['funnel']['finalists']} finalistas")
        execute_research(result,request,cache=recent_analyses(request['reuse_recent']),notify=notify)
        result['decision']='RESEARCH_ONLY'
        result['allocation_shortfall']='Los filtros cuantitativos no acreditan los criterios subjetivos pendientes. No hay compra automática ni obligación de invertir.'
        result['ranking_definition']='Índice de prioridad: valoración 30%, ratios sectoriales 25%, fragilidad del modelo 20%, riesgo histórico 15%, cobertura 10%. Pesos de política explícitos, no rentabilidad esperada ni probabilidad de éxito.'
        sequence.append(dict(stage='CANONICAL_VALUATION_STOCHASTIC_FILTERS_AND_CONSTRAINED_SHORTLIST',at=datetime.now(timezone.utc).isoformat()))
        persist(result,'discovery',identifier)
        with LOCK:JOBS[identifier].update(status='complete',progress=1,message='Búsqueda finalizada; ranking, exclusiones y déficits disponibles',result=deepcopy(result))
    except Exception as exc:
        with LOCK:JOBS[identifier].update(status='error',message=str(exc),error=type(exc).__name__)
