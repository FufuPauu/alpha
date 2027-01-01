"""Open the terminal using the workspace's private local runtime."""

import ctypes
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
from urllib.request import urlopen
import webbrowser
from finding_alphas.runtime import configure_environment


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT/".runtime"
FLAGS = subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0


def _ready(url):
    try:
        with urlopen(url+"/api/health",timeout=1) as response:
            return json.load(response).get("version")=="2.0.0"
    except (OSError, ValueError):
        return False


def _postgres_bin():
    found = shutil.which("pg_ctl")
    if found:
        return Path(found).parent
    homes = sorted((Path(os.getenv("ProgramFiles","C:/Program Files"))/"PostgreSQL").glob("*/bin"),
                   key=lambda item:int(item.parent.name) if item.parent.name.isdigit() else 0,reverse=True)
    if homes:
        return homes[0]
    raise RuntimeError("Instala PostgreSQL o configura ALPHAS_DATABASE_URL.")


def _bootstrap(env, log):
    if not env.get("ALPHAS_DATABASE_URL"):
        pg = _postgres_bin()
        cluster = RUNTIME/"postgres"
        dsn_file = RUNTIME/"database.url"
        if not (cluster/"PG_VERSION").exists():
            password = secrets.token_urlsafe(32)
            password_file = RUNTIME/"pg-init-password"
            password_file.write_text(password,encoding="ascii")
            try:
                subprocess.run([str(pg/"initdb"),"-D",str(cluster),"-U","alphas","--auth=scram-sha-256",
                                "--pwfile="+str(password_file),"--encoding=UTF8","--locale=C"],check=True,
                               stdout=log,stderr=log,creationflags=FLAGS)
                dsn_file.write_text(f"postgresql://alphas:{password}@127.0.0.1:55438/alphas",encoding="ascii")
            finally:
                password_file.unlink(missing_ok=True)
        if dsn_file.exists():
            env["ALPHAS_DATABASE_URL"] = dsn_file.read_text(encoding="ascii").strip()
        tool = [str(pg/"pg_ctl"),"-D",str(cluster)]
        status = subprocess.run(tool+["status"],stdout=log,stderr=log,creationflags=FLAGS)
        if status.returncode!=0:
            subprocess.run(tool+["-l",str(RUNTIME/"postgres.log"),"-o","-p 55438 -h 127.0.0.1","start"],
                           stdout=log,stderr=log,check=True,creationflags=FLAGS)
        if dsn_file.exists():
            import psycopg
            from psycopg.conninfo import conninfo_to_dict
            params = conninfo_to_dict(env["ALPHAS_DATABASE_URL"])
            params["dbname"] = "postgres"
            with psycopg.connect(**params,autocommit=True) as conn:
                if not conn.execute("SELECT 1 FROM pg_database WHERE datname='alphas'").fetchone():
                    conn.execute("CREATE DATABASE alphas")

    import psycopg
    dsn = env.get("ALPHAS_DATABASE_URL","postgresql://alphas@127.0.0.1:55438/alphas")
    with psycopg.connect(dsn,connect_timeout=5) as conn:
        table = conn.execute("SELECT to_regclass('paper_account')").fetchone()[0]
        exists = table and conn.execute("SELECT 1 FROM paper_account WHERE id=1").fetchone()
    if not exists:
        command = "init"
        subprocess.run([sys.executable,"-m","finding_alphas.cli",command],env=env,
                       cwd=ROOT,check=True,stdout=log,stderr=log,creationflags=FLAGS)


def main():
    background = "--background" in sys.argv[1:]
    runtime_env = os.environ.copy()
    profile = configure_environment(runtime_env)
    if profile["remote_url"]:
        # A cloud shortcut must never silently start a second local writer.
        if not background:
            webbrowser.open(profile["remote_url"])
        return
    url = "http://127.0.0.1:"+str(int(os.getenv("ALPHAS_PORT","8517")))
    if _ready(url):
        if not background:
            webbrowser.open(url)
        return
    if not (ROOT/"frontend"/"dist"/"index.html").is_file():
        raise RuntimeError("Compila la interfaz con npm ci y npm run build dentro de frontend.")
    RUNTIME.mkdir(exist_ok=True)
    process_flags = FLAGS | (subprocess.BELOW_NORMAL_PRIORITY_CLASS
                             if os.name=="nt" and profile["mode"]=="low" else 0)
    with (RUNTIME/"terminal.log").open("ab") as log:
        if (RUNTIME/"paper-authority").is_file() and not runtime_env.get("ALPHAS_DATABASE_URL"):
            runtime_env.setdefault("ALPHAS_ENABLE_PAPER_WRITES","1")
        _bootstrap(runtime_env,log)
        command = [sys.executable,"-m","finding_alphas.cli","serve","--with-worker"]
        if background:
            subprocess.run(command,env=runtime_env,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                           creationflags=process_flags,check=True)
            return
        process = subprocess.Popen(command,
                                   env=runtime_env,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                                   creationflags=process_flags | (subprocess.DETACHED_PROCESS if os.name=="nt" else 0),
                                   start_new_session=os.name!="nt")
        for _ in range(80):
            if _ready(url):
                webbrowser.open(url)
                return
            if process.poll() is not None:
                break
            time.sleep(.25)
        raise RuntimeError("El servidor no inició. Revisa .runtime/terminal.log.")


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        if os.name=="nt" and Path(sys.executable).stem=="pythonw" and "--background" not in sys.argv[1:]:
            ctypes.windll.user32.MessageBoxW(None,str(error),"Finding Alphas",16)
        else:
            raise
