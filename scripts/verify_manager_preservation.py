"""Capture/verify immutable history in read-only transactions, without starting workers."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from finding_alphas.config import Settings


def checkpoint():
    with psycopg.connect(Settings().dsn,row_factory=dict_row,connect_timeout=5) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        analyses = conn.execute('SELECT id,snapshot_hash,md5(snapshot::text) AS payload_hash FROM analysis').fetchall()
        events = conn.execute("""SELECT id,md5(jsonb_build_object('at',extract(epoch FROM at),'kind',kind,
            'symbol',symbol,'amount_cents',amount_cents,'payload',payload)::text) AS payload_hash FROM paper_event""").fetchall()
        account = conn.execute('SELECT * FROM paper_account ORDER BY id').fetchall()
        lots = conn.execute('SELECT * FROM paper_lot ORDER BY id').fetchall()
        mandate = conn.execute("SELECT value FROM app_config WHERE key='deployment_mandate'").fetchone()
    return dict(captured_at=datetime.now(timezone.utc).isoformat(),
                analyses={str(r['id']):[r['snapshot_hash'],r['payload_hash']] for r in analyses},
                events={r['id']:r['payload_hash'] for r in events},account=account,lots=lots,
                deployment_mandate=mandate['value'] if mandate else None)


def compare(before,after,*,strict_book=False):
    result = {}
    for name in ['analyses','events']:
        old,new = before[name],after[name]
        result[name] = dict(original_count=len(old),present_count=len(new),
            missing=[key for key in old if key not in new],
            changed=[key for key in old if key in new and old[key]!=new[key]],
            appended=len(set(new)-set(old)))
    result['mandate_preserved'] = before['deployment_mandate']==after['deployment_mandate']
    result['account_unchanged'] = before['account']==after['account']
    result['lots_unchanged'] = before['lots']==after['lots']
    result['strict_book'] = strict_book
    result['passed'] = (all(not result[name]['missing'] and not result[name]['changed'] for name in ['analyses','events'])
        and result['mandate_preserved'] and (not strict_book or result['account_unchanged'] and result['lots_unchanged']))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path)
    parser.add_argument('--strict-book',action='store_true')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc)
    directory = Path(__file__).resolve().parents[1]/'output'/'verification'/stamp.strftime('%Y%m%dT%H%M%SZ')
    directory.mkdir(parents=True,exist_ok=True)
    observed = checkpoint()
    # Normalize datetime-valued account metadata identically on capture and verification.
    observed = json.loads(json.dumps(observed,default=str))
    if args.baseline:
        result = compare(json.loads(args.baseline.read_text(encoding='utf-8')),observed,strict_book=args.strict_book)
        target = directory/'preservation-result.json'
        result['baseline'] = str(args.baseline.resolve())
        with target.open('x',encoding='utf-8') as stream:
            json.dump(result,stream,indent=2)
        print(json.dumps(result,indent=2))
        print('Evidence:',target)
        return 0 if result['passed'] else 1
    target = directory/'preservation-baseline.json'
    with target.open('x',encoding='utf-8') as stream:
        json.dump(observed,stream,indent=2)
    print(json.dumps(dict(baseline=str(target),analyses=len(observed['analyses']),events=len(observed['events']))))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
