"""Run all tests against a disposable database; retain timestamped evidence."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from finding_alphas.config import Settings


def main():
    sys.stdout.reconfigure(encoding="utf-8",errors="replace")
    root = Path(__file__).resolve().parents[1]
    started = datetime.now(timezone.utc)
    output = root/"output"/"verification"/started.strftime("%Y%m%dT%H%M%SZ")
    output.mkdir(parents=True,exist_ok=True)
    params = conninfo_to_dict(Settings().dsn)
    params["dbname"] = "postgres"
    database = "manager_revision_"+uuid4().hex+"_test"
    command = [sys.executable,"-m","pytest","-q","-ra","--capture=tee-sys"]
    with psycopg.connect(**params,autocommit=True,connect_timeout=5) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            params["dbname"] = database
            result = subprocess.run(command,cwd=root,env=dict(os.environ,ALPHAS_TEST_DATABASE_URL=make_conninfo(**params),PYTHONIOENCODING="utf-8"),
                                    stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace")
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    log = output/"pytest.txt"
    log.write_text(result.stdout,encoding="utf-8")
    record = dict(started_at=started.isoformat(),finished_at=datetime.now(timezone.utc).isoformat(),
                  command=command,exit_code=result.returncode,database=database,
                  isolation="New disposable database; temporary test storage; dropped after run",
                  output_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
    files = [*root.glob("src/**/*.py"),*root.glob("tests/*.py"),*root.glob("frontend/src/*"),
             Path(__file__),root/"scripts"/"evaluate_manager_evidence.py"]
    record["source_sha256"] = {str(path.relative_to(root)):hashlib.sha256(path.read_bytes()).hexdigest()
                                for path in files if path.is_file()}
    (output/"result.json").write_text(json.dumps(record,indent=2),encoding="utf-8")
    print(result.stdout)
    print("Evidence:",output)
    return result.returncode


if __name__=="__main__":
    raise SystemExit(main())
