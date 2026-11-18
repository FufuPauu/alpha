"""Hidden per-user watchdog: keep the local paper server alive without a browser."""
from pathlib import Path
import os,sys,time,json
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));os.chdir(ROOT)

def main():
    # Cloud owns execution. Never keep a desktop process resident in this mode.
    if (ROOT/'.cache/manager/cloud_authority.json').exists():return
    import msvcrt
    folder=ROOT/'.cache/manager';folder.mkdir(parents=True,exist_ok=True)
    lock=(folder/'background.lock').open('a+b');lock.seek(0)
    if lock.read(1)==b'':lock.write(b'0');lock.flush()
    lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:return
    from scripts.terminal_runtime import ensure_runtime
    from utils.runtime_identity import build_id
    while True:
        try:
            data=ensure_runtime(build_id());state=dict(status='RUNNING',server_pid=data.get('pid'),at=time.time())
            from scripts.cloud_sync import sync
            sync()
        except Exception as exc:state=dict(status='ERROR',reason=str(exc),at=time.time())
        (folder/'background_status.json').write_text(json.dumps(state),encoding='utf8')
        time.sleep(60)

if __name__=='__main__':main()
