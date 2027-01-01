"""Record a fresh test run in a newly created, isolated PostgreSQL database.

Run from the repository root with the project's Python environment. Credentials
are read from Settings and are never included in the evidence files.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from finding_alphas.config import Settings


def main():
    root = Path(__file__).resolve().parents[1]
    output = root / "docs/evidence/sector_2026-11-21"
    output.mkdir(parents=True, exist_ok=True)
    params = conninfo_to_dict(Settings().dsn)
    params["dbname"] = "postgres"
    database = f"sector_review_{uuid4().hex}_test"
    command = [sys.executable, "-m", "pytest", "-q", "-ra"]
    record = {"started_at_utc": datetime.now(timezone.utc).isoformat(),
              "python": sys.version, "platform": platform.platform(),
              "command": command, "database": database,
              "host": params.get("host"), "port": params.get("port"),
              "isolation": "New database; temporary test storage; dropped after run"}
    with psycopg.connect(**params, autocommit=True) as admin:
        record["postgresql"] = admin.execute("SELECT version()").fetchone()[0]
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            params["dbname"] = database
            env = dict(os.environ, ALPHAS_TEST_DATABASE_URL=make_conninfo(**params))
            result = subprocess.run(command, cwd=root, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            log = output / "pytest.txt"
            log.write_text(result.stdout, encoding="utf-8")
            record.update(exit_code=result.returncode,
                          output_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    record["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    (output / "pytest.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(result.stdout)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
