"""Synchronize the private cloud ledger; never creates local orders."""
from pathlib import Path
import base64,json,os,shutil,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[1]
MARKER=ROOT/'.cache/manager/cloud_authority.json'
QUIET_PROCESS=dict(creationflags=subprocess.CREATE_NO_WINDOW) if os.name=='nt' else {}

def gh(*args,input_data=None):
    binary=ROOT/'.cache/tools/gh/bin/gh.exe'
    command=str(binary) if binary.exists() else shutil.which('gh')
    if not command:raise ValueError('GitHub CLI is required for private cloud synchronization')
    return subprocess.run([command,*args],cwd=ROOT,input=input_data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          check=True,timeout=35,**QUIET_PROCESS).stdout

def sync():
    if not MARKER.exists():return
    config=json.loads(MARKER.read_text(encoding='utf8'))
    subprocess.run(['git','fetch','--quiet','origin','paper-state:refs/remotes/origin/paper-state'],cwd=ROOT,check=True,timeout=40,
                   stdout=subprocess.PIPE,stderr=subprocess.PIPE,**QUIET_PROCESS)
    revision=subprocess.check_output(['git','rev-parse','origin/paper-state'],cwd=ROOT,text=True,**QUIET_PROCESS).strip()
    if revision==config.get('revision'):return
    content=subprocess.check_output(['git','show','origin/paper-state:state.tar.gz'],cwd=ROOT,timeout=20,**QUIET_PROCESS)
    if len(content)>50_000_000:raise ValueError('Cloud checkpoint exceeds synchronization limit')
    from scripts.cloud_paper import restore
    with tempfile.NamedTemporaryFile(suffix='.tar.gz',delete=False) as f:f.write(content);name=f.name
    try:restore(Path(name))
    finally:Path(name).unlink(missing_ok=True)
    config['revision']=revision;config['last_sync_at']=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
    MARKER.write_text(json.dumps(config),encoding='utf8')

def configure(request):
    config=json.loads(MARKER.read_text(encoding='utf8'));repo=config['repository']
    import re
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo):raise ValueError('Invalid cloud repository')
    endpoint=f'repos/{repo}/contents/config.json?ref=paper-state'
    existing=json.loads(gh('api',endpoint));policy=json.loads(base64.b64decode(existing['content']))
    policy['enabled']=request.enabled
    if request.allow_provisional is not None:policy['allow_provisional']=request.allow_provisional
    if request.research_request is not None:policy['research_request']=request.research_request.model_dump()
    body=dict(message='Update cloud paper policy',branch='paper-state',sha=existing['sha'],
              content=base64.b64encode(json.dumps(policy).encode()).decode())
    gh('api',f'repos/{repo}/contents/config.json','--method','PUT','--input','-',input_data=json.dumps(body).encode())
    gh('variable','set','CLOUD_PAPER_ENABLED','--repo',repo,'--body','true' if request.enabled else 'false')
    config['enabled']=request.enabled;MARKER.write_text(json.dumps(config),encoding='utf8')
    if request.enabled:gh('workflow','run','paper-cloud.yml','--repo',repo)
    return dict(policy,execution_location='GITHUB_ACTIONS',requirement='Runs on GitHub without PC; pause applies to subsequent rounds')
