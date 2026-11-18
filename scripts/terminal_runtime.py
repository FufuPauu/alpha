"""Single-start local runtime with ownership checks and source versioning."""
from pathlib import Path
import json
import os
import subprocess
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
PORT=8517
URL=f"http://127.0.0.1:{PORT}"
FOLDER=ROOT/".cache"/"launcher"


def health():
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(URL+"/health",timeout=.8) as response:
            data=json.loads(response.read(65536))
            if response.status==200 and data.get("service")=="finding-alphas" and data.get("interface")=="terminal-2" and Path(data.get("workspace","")).resolve()==ROOT:
                return data
    except (OSError,ValueError,TypeError):pass
    return None


def ready():return health() is not None


def own_server(data):
    """A Windows venv redirects to base pythonw; verify port AND cwd instead."""
    import psutil
    candidates=[]
    if isinstance(data.get("pid"),int):candidates.append(data["pid"])
    else:
        candidates=[c.pid for c in psutil.net_connections(kind="tcp") if c.status==psutil.CONN_LISTEN and c.laddr.port==PORT and c.laddr.ip in {"127.0.0.1","::1"} and c.pid]
    for pid in candidates:
        try:
            process=psutil.Process(pid);args=process.cmdline()
            if (Path(process.cwd()).resolve()==ROOT and "uvicorn" in args and "api.app:app" in args
                and "--port" in args and args[args.index("--port")+1]==str(PORT)
                and Path(process.exe()).name.lower() in {"pythonw.exe","python.exe","python","python3","python3.10"}):
                return process
        except (psutil.Error,OSError,IndexError):continue
    return None


def _acquire_lock(handle):
    handle.seek(0)
    if os.name=="nt":
        import msvcrt
        msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
    else:
        import fcntl
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)


def _release_lock(handle):
    handle.seek(0)
    if os.name=="nt":
        import msvcrt
        msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
    else:
        import fcntl
        fcntl.flock(handle,fcntl.LOCK_UN)


def ensure_runtime(expected_build):
    data=health()
    if data and data.get("build")==expected_build:return data
    FOLDER.mkdir(parents=True,exist_ok=True)
    with (FOLDER/"start.lock").open("a+b") as handle:
        if handle.seek(0,2)==0:handle.write(b"0");handle.flush()
        acquired=False
        for _ in range(120):
            try:_acquire_lock(handle);acquired=True;break
            except OSError:
                data=health()
                if data and data.get("build")==expected_build:return data
                time.sleep(.1)
        if not acquired:raise RuntimeError("Hay otro arranque en curso. Vuelve a abrir PLAY en unos segundos.")
        try:
            data=health()
            if data and data.get("build")==expected_build:return data
            if data:
                if data.get("active_analyses",0)>0:return data
                process=own_server(data)
                if process is None:raise RuntimeError("El puerto 8517 tiene una instancia que no se puede verificar. No se ha cerrado ningún proceso ajeno.")
                process.terminate();process.wait(timeout=6)
            python=ROOT/".venv"/("Scripts/pythonw.exe" if os.name=="nt" else "bin/python")
            if not python.exists():raise RuntimeError("Falta el entorno Python .venv del proyecto.")
            env=dict(os.environ,PYTHONIOENCODING="utf-8",PYTHONUTF8="1",OMP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="2",MKL_NUM_THREADS="2",FINDING_ALPHAS_DESKTOP_IDLE_SECONDS='180')
            with (FOLDER/"terminal.log").open("ab") as log:
                process=subprocess.Popen([str(python),"-m","uvicorn","api.app:app","--host","127.0.0.1","--port",str(PORT),"--no-access-log"],
                    cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
            for _ in range(120):
                data=health()
                if data and data.get("build")==expected_build:
                    (FOLDER/"dashboard.pid").write_text(str(data.get("pid",process.pid)),encoding="ascii")
                    return data
                if process.poll() not in (None,0):raise RuntimeError("La terminal no pudo arrancar. Consulta .cache/launcher/terminal.log.")
                time.sleep(.1)
            raise RuntimeError("La terminal no respondió a tiempo. Consulta .cache/launcher/terminal.log.")
        finally:_release_lock(handle)
