"""Back up the historical research/book and prove restoration in a disposable DB."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict,make_conninfo
from finding_alphas.config import Settings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,required=True)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    directory=args.baseline.resolve().parent
    target=directory/'historical-book-and-research-verified.dump'
    if target.exists():
        raise SystemExit('The backup destination already exists.')
    params=conninfo_to_dict(Settings().dsn)
    environment=dict(os.environ,**{'PG'+name:value for key,name in
        [('host','HOST'),('port','PORT'),('user','USER'),('password','PASSWORD'),('dbname','DATABASE')]
        if (value:=params.get(key)) is not None})
    binaries=Path('C:/Program Files/PostgreSQL/17/bin')
    tables=['analysis','evaluation_capture','paper_account','paper_event','paper_lot','paper_mark',
            'paper_decision','paper_nav','manager_run','manager_decision','app_config','legacy_analysis']
    command=[str(binaries/'pg_dump.exe'),'--no-password','--format=custom','--no-owner','--no-acl',
             '--file='+str(target),*[f'--table={table}' for table in tables]]
    subprocess.run(command,env=environment,check=True,capture_output=True,timeout=120)
    database='preservation_restore_'+uuid4().hex+'_test'
    record=dict(started_at=datetime.now(timezone.utc).isoformat(),backup=str(target),
        bytes=target.stat().st_size,sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        tables=tables,database=database)
    admin_params=params | {'dbname':'postgres'}
    with psycopg.connect(**admin_params,autocommit=True,connect_timeout=5) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(database)))
        try:
            restore=subprocess.run([str(binaries/'pg_restore.exe'),'--no-password','--exit-on-error',
                '--no-owner','--no-acl','--dbname='+database,str(target)],env=environment,
                capture_output=True,text=True,timeout=120)
            record['restore_exit_code']=restore.returncode
            if restore.returncode:
                raise RuntimeError('Backup restore failed; see pg_restore status.')
            verification=subprocess.run([sys.executable,str(root/'scripts/verify_manager_preservation.py'),
                '--baseline',str(args.baseline.resolve()),'--strict-book'],cwd=root,
                env=dict(os.environ,ALPHAS_DATABASE_URL=make_conninfo(**(params | {'dbname':database}))),
                capture_output=True,text=True,timeout=60)
            record['verification_exit_code']=verification.returncode
            record['verification_output']=verification.stdout
        finally:
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(database)))
            record['temporary_database_removed']=True
            record['finished_at']=datetime.now(timezone.utc).isoformat()
            (directory/'backup-restore-result.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k!='verification_output'},indent=2))
    return record['verification_exit_code']


if __name__=='__main__':
    raise SystemExit(main())
