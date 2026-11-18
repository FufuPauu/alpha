"""Persistent paper research cycles; execution uses the same reviewed ticket gate."""
from pathlib import Path
from datetime import datetime,timezone
from threading import Event,Thread,RLock
import json,math,time
from decimal import Decimal

CLOUD_AUTHORITY=Path('.cache/manager/cloud_authority.json')
PATH=Path('.cache/manager/autonomy.json');STOP=Event();LOCK=RLock();THREAD=None
STATE=dict(enabled=True,interval_seconds=21600,cycles=[],mode='PAPER_ONLY',allow_provisional=True)

def save():
    PATH.parent.mkdir(parents=True,exist_ok=True)
    temp=PATH.with_suffix('.tmp');temp.write_text(json.dumps(STATE),encoding='utf8');temp.replace(PATH)

def execute(candidate):
    selection_filters=candidate.get('selection_filters') or {}
    import os
    if CLOUD_AUTHORITY.exists() and os.environ.get('FINDING_ALPHAS_CLOUD')!='1':raise ValueError('Cloud is the sole paper ledger writer; local fills disabled')
    from api.desktop import analysis
    from api.paper_manager import ticket,Ticket
    from financial_core.paper_manager import PaperManager
    from data.portfolio_marks import mark_portfolio
    identifier=candidate.get('analysis_id') or candidate.get('id')
    if not identifier:raise ValueError('Candidate has no analysis identity')
    result=analysis(identifier)
    candidate=dict(candidate,style=candidate.get('research_style') or candidate.get('style'))
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    checks=data.get('paper_execution_checks',{})
    provisional=STATE.get('allow_provisional',False) and (result.get('investment_gate',{}).get('status')!='VALIDATED' or set(checks)!={'macro','micro','company','sector','theme','news'})
    if provisional:
        from financial_core.provisional_policy import assess
        candidate,checks=assess(candidate,result)
        candidate=dict(candidate,style=candidate.get('research_style'))
    elif result.get('investment_gate',{}).get('status')!='VALIDATED':raise ValueError('Thesis not validated; no automatic evidence approval')
    if candidate.get('quantitative_eligible') is not True:raise ValueError('Company has not passed quantitative selection filters')
    upside=result.get('final',{}).get('upside')
    if not isinstance(upside,(int,float)) or not math.isfinite(upside) or upside<=0:raise ValueError('No positive model upside; no purchase')
    if not provisional and set(checks)!={'macro','micro','company','sector','theme','news'}:raise ValueError('Missing six sourced execution checks: macro/micro/company/sector/theme/news')
    ledger=PaperManager().state()
    if any(lot['ticker']==candidate['ticker'] for lot in ledger['lots']):return dict(action='HOLD',reason='Position already held')
    marks=mark_portfolio(dict(ledger,lots=[dict(ticker=candidate['ticker'],remaining=1,cost=0,region=candidate['region'],style=candidate['style'])]))
    quote=marks['positions'][0]
    if quote['status']!='OBSERVED':raise ValueError('No observed EUR quote: '+quote.get('reason',''))
    filters=selection_filters
    fundamental_cap=data.get('fundamentals',{}).get('market_cap')
    if filters.get('min_cap_eur') is not None or filters.get('max_cap_eur') is not None:
        if not isinstance(fundamental_cap,(int,float)) or not math.isfinite(fundamental_cap) or fundamental_cap<=0:raise ValueError('No current market cap to recheck selection')
        cap_eur=Decimal(str(fundamental_cap))*Decimal(quote['eur_per_currency'])
        if filters.get('min_cap_eur') is not None and cap_eur<Decimal(str(filters['min_cap_eur'])):raise ValueError('Current market cap below selected minimum')
        if filters.get('max_cap_eur') is not None and cap_eur>Decimal(str(filters['max_cap_eur'])):raise ValueError('Current market cap above selected maximum')
    exact_price=(Decimal(quote['price'])*Decimal(quote['eur_per_currency']) if 'price' in quote and 'eur_per_currency' in quote
                 else Decimal(quote['market_value_cents'])/100)
    price=float(exact_price)
    book_capital=ledger.get('cash_eur',ledger['available_eur'])+sum(lot.get('cost',0) for lot in ledger['lots'])/100
    budget=min(500.,book_capital*.02,max(0.,ledger['available_eur']-book_capital*.10)) if provisional else min(1000.,ledger['available_eur'])
    quantity=int(Decimal(str(budget))//exact_price)
    if quantity<1:raise ValueError('Insufficient available capital after tax reserve')
    request=Ticket(request_id='auto-'+identifier,side='BUY',ticker=candidate['ticker'],quantity=quantity,price_eur=price,
        region=candidate['region'],style=candidate['style'],analysis_id=identifier,
        thesis=('PROVISIONAL experimental paper entry; qualitative gaps pending: ' if provisional else 'Paper execution of sourced, validated thesis ')+identifier,checks=checks)
    if provisional:
        from financial_core.provisional_policy import POLICY
        PaperManager().trade(**request.model_dump(),execution_policy=POLICY)
    else:ticket(request)
    return dict(action='BUY',quantity=quantity,price_eur=price,analysis_id=identifier,simulation=True,
                execution_policy='PROVISIONAL_PAPER_V1' if provisional else 'VALIDATED',
                unverified_risks=checks.get('qualitative',{}).get('gaps',[]) if provisional else [])

def step():
    from api.discovery_jobs import submit,status as discovery_status
    pending=STATE.get('current_job')
    if not pending:
        policy=STATE.get('research_request') or {}
        job=submit(policy.get('pages',0),policy.get('deep_count',10),research_budget=policy.get('research_budget',30),
            simulations=policy.get('simulations',5000),filters=policy.get('filters'),rf_by_currency=policy.get('rf_by_currency'),
            erp=policy.get('erp'),verify_sec=policy.get('verify_sec',True),reuse_recent=True,restart_universe=True)
        with LOCK:STATE['current_job']=job['id'];STATE['phase']='RESEARCHING';save()
        return
    observed=discovery_status(pending)
    if observed['status']=='running':return
    cycle=dict(at=datetime.now(timezone.utc).isoformat(),job=pending,decisions=[])
    if observed['status']=='complete':
        for candidate in observed['result'].get('ranked_analyses',[]):
            if not STATE.get('enabled') or STOP.is_set():break
            candidate=dict(candidate,selection_filters=observed['result'].get('request',{}).get('filters',{}))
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
    if CLOUD_AUTHORITY.exists():return
    try:STATE.update(json.loads(PATH.read_text(encoding='utf8')))
    except (OSError,ValueError):pass
    pending=STATE.get('current_job')
    if pending:
        from api.desktop import CACHE
        if not (CACHE/(pending+'.json')).exists():STATE.pop('current_job',None)
    STOP.clear();THREAD=Thread(target=run,name='paper-autonomy',daemon=True);THREAD.start()


def status():
    if CLOUD_AUTHORITY.exists():
        try:
            saved=json.loads(PATH.read_text(encoding='utf8'))
            authority=json.loads(CLOUD_AUTHORITY.read_text(encoding='utf8'))
            saved['enabled']=authority.get('enabled',saved.get('enabled'))
            return dict(saved,execution_location='GITHUB_ACTIONS',alive=False,
                requirement='Cloud scheduled rounds continue with the PC off; local terminal is a synchronized viewer')
        except (OSError,ValueError):pass
    with LOCK:return dict(STATE,alive=bool(THREAD and THREAD.is_alive()),requirement='Computer and local server running; no operation while powered off')
