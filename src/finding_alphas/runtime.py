"""Resource profiles and remote-launch routing, without importing numerical libraries."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


ROOT=Path(__file__).resolve().parents[2]
THREAD_VARIABLES=("OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS",
                  "VECLIB_MAXIMUM_THREADS","BLIS_NUM_THREADS","POLARS_MAX_THREADS")
PROFILES={"low":dict(workers=2,numeric_threads=1),"balanced":dict(workers=3,numeric_threads=2)}


def runtime_profile(environ=None,*,root=ROOT):
    env=os.environ if environ is None else environ
    path=root/".runtime"/"runtime-profile.json"
    saved=json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    mode=env.get("ALPHAS_RESOURCE_MODE") or saved.get("mode","balanced")
    if mode not in PROFILES:
        raise ValueError("ALPHAS_RESOURCE_MODE debe ser low o balanced.")
    workers=min(8,max(1,int(env.get("ALPHAS_WORKERS",PROFILES[mode]["workers"]))))
    threads=min(8,max(1,int(env.get("ALPHAS_NUMERIC_THREADS",PROFILES[mode]["numeric_threads"]))))
    remote=env.get("ALPHAS_REMOTE_URL") or saved.get("remote_url")
    if remote:
        url=urlsplit(remote)
        if (not url.hostname or url.username or url.password or
                not (url.scheme=="https" or url.scheme=="http" and url.hostname in {"127.0.0.1","localhost","::1"})):
            raise ValueError("La URL remota requiere HTTPS o un túnel de loopback, sin credenciales incrustadas.")
    return dict(mode=mode,workers=workers,numeric_threads=threads,remote_url=remote)


def configure_environment(environ=None,*,root=ROOT):
    env=os.environ if environ is None else environ
    profile=runtime_profile(env,root=root)
    env["ALPHAS_RESOURCE_MODE"]=profile["mode"]
    env["ALPHAS_WORKERS"]=str(profile["workers"])
    env["ALPHAS_NUMERIC_THREADS"]=str(profile["numeric_threads"])
    for key in THREAD_VARIABLES:
        env[key]=str(profile["numeric_threads"])
    return profile
