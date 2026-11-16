"""Persistent paper research cycles; execution uses the same reviewed ticket gate."""
from pathlib import Path
from datetime import datetime,timezone
from threading import Event,Thread,RLock
import json,math,time

PATH=Path('.cache/manager/autonomy.json');STOP=Event();LOCK=RLock();THREAD=None
STATE=dict(enabled=True,interval_seconds=21600,cycles=[],mode='PAPER_ONLY')

def save():
    PATH.parent.mkdir(parents=True,exist_ok=True)
    temp=PATH.with_suffix('.tmp');temp.write_text(json.dumps(STATE),encoding='utf8');temp.replace(PATH)

def execute(candidate):
    from api.desktop import analysis
    from api.paper_manager import ticket,Ticket
    from financial_core.paper_manager import PaperManager
    from data.portfolio_marks import mark_portfolio
    identifier=candidate.get('analysis_id') or candidate.get('id')
    if not identifier:raise ValueError('Candidate has no analysis identity')
    result=analysis(identifier)
    candidate=dict(candidate,style=candidate.get('research_style') or candidate.get('style'))
    if result.get('investment_gate',{}).get('status')!='VALIDATED':raise ValueError('Thesis not validated; no automatic evidence approval')
    if candidate.get('quantitative_eligible') is not True:raise ValueError('Company has not passed quantitative selection filters')
    upside=result.get('final',{}).get('upside')
    if not isinstance(upside,(int,float)) or not math.isfinite(upside) or upside<=0:raise ValueError('No positive model upside; no purchase')
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    checks=data.get('paper_execution_checks',{})
    if set(checks)!={'macro','micro','company','sector','theme','news'}:raise ValueError('Missing six sourced execution checks: macro/micro/company/sector/theme/news')
    ledger=PaperManager().state()
    if any(lot['ticker']==candidate['ticker'] for lot in ledger['lots']):return dict(action='HOLD',reason='Position already held')
    marks=mark_portfolio(dict(ledger,lots=[dict(ticker=candidate['ticker'],remaining=1,cost=0,region=candidate['region'],style=candidate['style'])]))
    quote=marks['positions'][0]
    if quote['status']!='OBSERVED':raise ValueError('No observed EUR quote: '+quote.get('reason',''))
    price=quote['market_value_cents']/100
    quantity=math.floor(min(1000.,ledger['available_eur'])/price)
    if quantity<1:raise ValueError('Insufficient available capital after tax reserve')
    request=Ticket(request_id='auto-'+identifier,side='BUY',ticker=candidate['ticker'],quantity=quantity,price_eur=price,
        region=candidate['region'],style=candidate['style'],analysis_id=identifier,
        thesis='Paper execution of sourced, validated thesis '+identifier,checks=checks)
    ticket(request)
    return dict(action='BUY',quantity=quantity,price_eur=price,analysis_id=identifier,simulation=True)

def step():
    from api.discovery_jobs import submit,status as discovery_status
    pending=STATE.get('current_job')
    if not pending:
        job=submit(0,10,research_budget=30,reuse_recent=True,restart_universe=True)
        with LOCK:STATE['current_job']=job['id'];STATE['phase']='RESEARCHING';save()
        return
    observed=discovery_status(pending)
    if observed['status']=='running':return
    cycle=dict(at=datetime.now(timezone.utc).isoformat(),job=pending,decisions=[])
    if observed['status']=='complete':
        for candidate in observed['result'].get('ranked_analyses',[]):
            if not STATE.get('enabled') or STOP.is_set():break
            try:decision=execute(candidate)
            except Exception as exc:decision=dict(action='BLOCKED',reason=str(exc))
            cycle['decisions'].append(dict(ticker=candidate['ticker'],**decision))
    else:cycle['error']=observed.get('message','Discovery failed')
    with LOCK:
        STATE['cycles']=(STATE.get('cycles',[])+[cycle])[-30:]
        STATE['phase']='WAITING';STATE.pop('current_job',None)
        STATE['next_cycle_at']=time.time()+STATE['interval_seconds'];save()


def run():
    while not STOP.is_set():
        try:
            due=STATE.get('current_job') or time.time()>=STATE.get('next_cycle_at',0)
            if STATE.get('enabled') and due:step()
        except Exception as exc:
            with LOCK:STATE['last_error']=str(exc);save()
        STOP.wait(60)


def resume():
    global THREAD
    import os
    if os.environ.get('PYTEST_CURRENT_TEST') or (THREAD and THREAD.is_alive()):return
    try:STATE.update(json.loads(PATH.read_text(encoding='utf8')))
    except (OSError,ValueError):pass
    pending=STATE.get('current_job')
    if pending:
        from api.desktop import CACHE
        if not (CACHE/(pending+'.json')).exists():STATE.pop('current_job',None)
    STOP.clear();THREAD=Thread(target=run,name='paper-autonomy',daemon=True);THREAD.start()


def status():
    with LOCK:return dict(STATE,alive=bool(THREAD and THREAD.is_alive()),requirement='Computer and local server running; no operation while powered off')
