"""Bounded scheduled paper runner and allowlisted durable checkpoints."""
from pathlib import Path
import argparse,hashlib,io,json,os,sqlite3,subprocess,sys,tarfile,time
from contextlib import closing
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));os.chdir(ROOT)
FILES={'.cache/manager/paper.sqlite','.cache/manager/research_visits.json',
       '.cache/manager/autonomy.json','.cache/manager/cloud_universe.json','.cache/manager/cloud_runs.json'}

def allowed(name):
    import re
    return name in FILES or bool(re.fullmatch(r'\.cache/terminal/[a-f0-9]{32}\.(json|sha256)',name))

def restore(path):
    import tempfile
    with tarfile.open(path,'r:gz') as archive:
        members=archive.getmembers()
        if sum(m.size for m in members)>150_000_000:raise ValueError('Checkpoint too large')
        for m in members:
            if not m.isfile() or not allowed(m.name):raise ValueError('Checkpoint path/type rejected: '+m.name)
        with tempfile.TemporaryDirectory() as folder:
            staging=Path(folder)
            for m in members:
                target=staging/m.name;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(archive.extractfile(m).read())
            db=staging/'.cache/manager/paper.sqlite'
            if not db.exists():raise ValueError('Checkpoint missing ledger; refusing to reset capital')
            with closing(sqlite3.connect(db)) as c:
                if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Invalid ledger')
                tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {'meta','events','lots'}<=tables:raise ValueError('Incomplete ledger schema')
                if c.execute("SELECT value FROM meta WHERE key='cash'").fetchone() is None:raise ValueError('Missing cash balance')
            for m in sorted(members,key=lambda m:m.name!='.cache/manager/paper.sqlite'):
                target=ROOT/m.name;target.parent.mkdir(parents=True,exist_ok=True)
                temporary=target.with_suffix(target.suffix+'.cloudtmp')
                temporary.write_bytes((staging/m.name).read_bytes());temporary.replace(target)

def checkpoint(path):
    from financial_core.paper_manager import PaperManager
    state=PaperManager().state();names=set(FILES)
    for event in state['events']:
        identifier=event['payload'].get('analysis_id','')
        for ext in ('json','sha256'):
            name=f'.cache/terminal/{identifier}.{ext}'
            if allowed(name):names.add(name)
    # Keep the latest researched reports too, not only purchased companies.
    # Bound optional snapshots so a checkpoint cannot outgrow restore limits.
    runs_path=ROOT/'.cache/manager/cloud_runs.json'
    if runs_path.exists():
        runs=json.loads(runs_path.read_text(encoding='utf8'));remaining=55_000_000
        for record in reversed((runs[-1] if runs else {}).get('items',[])):
            identifier=record.get('analysis_id','')
            paths=[f'.cache/terminal/{identifier}.{ext}' for ext in ('json','sha256')]
            paths=[name for name in paths if allowed(name) and (ROOT/name).exists()]
            size=sum((ROOT/name).stat().st_size for name in paths if name not in names)
            if size<=remaining:names.update(paths);remaining-=size
    if sum((ROOT/name).stat().st_size for name in names if (ROOT/name).exists())>145_000_000:
        raise ValueError('Protected checkpoint exceeds restore limit; previous remote ledger retained')
    temporary=Path(str(path)+'.tmp');temporary.parent.mkdir(parents=True,exist_ok=True)
    with tarfile.open(temporary,'w:gz') as archive:
        for name in sorted(names):
            source=ROOT/name
            if not source.exists():continue
            if name.endswith('paper.sqlite'):
                backup=ROOT/'.cache/manager/cloud-ledger-backup.sqlite'
                with closing(sqlite3.connect(source)) as c,closing(sqlite3.connect(backup)) as out:c.backup(out)
                archive.add(backup,arcname=name);backup.unlink()
            else:archive.add(source,arcname=name)
    temporary.replace(path)

def child(mode,path,seconds):
    subprocess.run([sys.executable,__file__,mode,str(path)],timeout=seconds,check=True,
                   env=dict(os.environ,FINDING_ALPHAS_CLOUD='1',PYTHONUNBUFFERED='1'))

def run(output,budget=210):
    from api import paper_autonomy as auto
    from financial_core.company_screening import research_queue,prescreen
    started=time.monotonic();deadline=started+budget
    state_path=Path('.cache/manager/autonomy.json')
    auto.STATE.update(json.loads(state_path.read_text(encoding='utf8')))
    config=Path('.cloud-state/config.json')
    if config.exists():auto.STATE.update(json.loads(config.read_text(encoding='utf8')))
    auto.STATE.update(phase='CLOUD_RESEARCHING',execution_location='GITHUB_ACTIONS');auto.save()
    auto.STOP.clear();policy=auto.STATE.get('research_request') or {}
    run_record=dict(at=auto.datetime.now(auto.timezone.utc).isoformat(),mode='PAPER_ONLY',items=[],source_errors=[])
    universe=Path('.cache/manager/cloud_universe.json');fresh=Path('.cache/manager/cloud_fresh.json')
    try:
        if not auto.STATE.get('enabled'):
            run_record['stop_reason']='PAUSED';return
        try:child('--discover',fresh,min(65,max(1,deadline-time.monotonic()-30)))
        except (subprocess.SubprocessError,OSError) as exc:run_record['source_errors'].append(type(exc).__name__)
        saved=json.loads(universe.read_text(encoding='utf8')) if universe.exists() else dict(items=[])
        if fresh.exists():
            incoming=json.loads(fresh.read_text(encoding='utf8'));fresh.unlink()
            merged={r['ticker']:r for r in saved.get('items',[])};merged.update({r['ticker']:r for r in incoming.get('items',[])})
            saved=dict(items=list(merged.values()),coverage=incoming.get('coverage',[]))
        today=auto.datetime.now(auto.timezone.utc).date()
        def recent(row):
            try:return 0<=(today-auto.datetime.fromisoformat(str(row['as_of'])[:10]).date()).days<=7
            except (KeyError,ValueError,TypeError):return False
        run_record['recent_listing_observations']=sum(recent(r) for r in saved.get('items',[]))
        saved['inventory_note']='Persistent listing directory; old observations are ranking inputs, never executable prices. Quotes and valuation inputs are fetched again.'
        universe.parent.mkdir(parents=True,exist_ok=True);universe.write_text(json.dumps(saved),encoding='utf8')
        visits_path=Path('.cache/manager/research_visits.json')
        visits=json.loads(visits_path.read_text(encoding='utf8')) if visits_path.exists() else {}
        from data.research_identity import apply_visits,record_visit
        apply_visits(saved['items'],visits)
        screened=prescreen(saved['items'],policy.get('filters'))
        queue=research_queue(screened['items'],policy.get('research_budget',25),policy.get('rf_by_currency'))
        run_record.update(universe=len(saved['items']),prefilter=screened['eligible_count'],queued=len(queue['items']))
        for candidate in queue['items']:
            remaining=deadline-time.monotonic()
            if remaining<35:run_record['stop_reason']='TIME_BUDGET';break
            request=dict(candidate=candidate,request=dict(rf_by_currency=policy.get('rf_by_currency',{}),simulations=policy.get('simulations',5000),
                erp=policy.get('erp'),filters=policy.get('filters',{}),verify_sec=policy.get('verify_sec',True)))
            task=Path('.cache/manager/cloud_task.json');task.write_text(json.dumps(request),encoding='utf8')
            record=dict(ticker=candidate['ticker'],action='BLOCKED')
            try:
                child('--candidate',task,min(85,remaining-20));result=json.loads(task.with_suffix('.result.json').read_text(encoding='utf8'))
                record.update(analysis_id=result.get('analysis_id'),status=result.get('status'),filter_failures=result.get('filter_failures'))
                record.update(auto.execute(dict(result,selection_filters=policy.get('filters',{}))))
            except Exception as exc:record['reason']=str(exc)[:1500]
            run_record['items'].append(record);record_visit(visits,candidate)
            visits_path.write_text(json.dumps(visits),encoding='utf8')
    except Exception as exc:run_record['error']=str(exc)[:1500]
    finally:
        run_record['elapsed_seconds']=round(time.monotonic()-started,2)
        runs_path=Path('.cache/manager/cloud_runs.json')
        runs=json.loads(runs_path.read_text(encoding='utf8')) if runs_path.exists() else []
        runs=(runs+[run_record])[-30:];runs_path.write_text(json.dumps(runs),encoding='utf8')
        auto.STATE.update(phase='CLOUD_WAITING',last_cloud_run=run_record)
        auto.STATE['cycles']=(auto.STATE.get('cycles',[])+[dict(at=run_record['at'],decisions=run_record['items'])])[-30:]
        auto.STATE.pop('current_job',None);auto.save();checkpoint(output)
        Path('.cloud-state/latest.json').write_text(json.dumps(run_record,indent=2),encoding='utf8')
        summary=os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:
            with open(summary,'a',encoding='utf8') as stream:
                stream.write('## Paper manager\n\n```json\n'+json.dumps(run_record,indent=2)+'\n```\n')
        print(json.dumps(run_record),flush=True)

if __name__=='__main__':
    mode,path=sys.argv[1:3];path=Path(path)
    if mode=='--restore':restore(path)
    elif mode=='--checkpoint':checkpoint(path)
    elif mode=='--run':run(path)
    elif mode=='--discover':
        from data.company_discovery import discover
        policy=json.loads(Path('.cache/manager/autonomy.json').read_text(encoding='utf8')).get('research_request') or {}
        path.write_text(json.dumps(discover(pages=1,refresh=False,filters=policy.get('filters'))),encoding='utf8')
    elif mode=='--candidate':
        from api.discovery_jobs import research_candidate
        request=json.loads(path.read_text(encoding='utf8'))
        result=research_candidate(request['candidate'],request['request'],{})
        path.with_suffix('.result.json').write_text(json.dumps(result),encoding='utf8')
    else:raise ValueError('Unknown cloud operation')
