"""Run current manager rules from 2010, or audit available historical inputs.

Use python -m scripts.run_manager_backtest --output <directory>.
Supply --dataset <historical-packet.json> to execute the reconstruction and replay.
"""
from finding_alphas.runtime import configure_environment
configure_environment()

import argparse
from datetime import date,timedelta
from hashlib import sha256
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from finding_alphas.config import Settings,ROOT
from finding_alphas.db import now
from finding_alphas.portfolio.adaptive_policy import BANDS
from finding_alphas.portfolio.policy import DEFAULT_FILTERS
from finding_alphas.research.manager_backtest import run_manager_backtest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--compare-trade-discipline",action="store_true")
    parser.add_argument("--start",type=date.fromisoformat,default=date(2010,1,1))
    parser.add_argument("--end",type=date.fromisoformat,default=now().date()-timedelta(days=1))
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with psycopg.connect(Settings().dsn,row_factory=dict_row,connect_timeout=5) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        policy=db.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
        account=db.execute("SELECT initial_cents FROM paper_account WHERE id=1").fetchone()
        catalog=db.execute("""SELECT country,count(*) records,count(*) FILTER(WHERE cik IS NOT NULL) with_cik
            FROM instrument GROUP BY country ORDER BY records DESC""").fetchall()
        captures=db.execute("SELECT min(at) first_capture,count(DISTINCT symbol) symbols FROM evaluation_capture").fetchone()
        ciks=[r["cik"] for r in db.execute("SELECT DISTINCT cik FROM instrument WHERE cik IS NOT NULL")]
        keys=[sha256(json.dumps(["sec",f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010}.json",None],
            sort_keys=True).encode()).hexdigest() for cik in ciks]
        cached=db.execute("SELECT count(*) count FROM source_response WHERE cache_key=ANY(%s)",(keys,)).fetchone()
    filters=policy["value"] if policy else DEFAULT_FILTERS
    initial=account["initial_cents"] if account else 2_500_000
    files=[*sorted((ROOT/"src/finding_alphas/portfolio").glob("*.py")),
           *sorted((ROOT/"src/finding_alphas/research").glob("*.py"))]
    protocol=dict(registered_at=now().isoformat(),start=str(args.start),end=str(args.end),
        initial_capital_eur=initial/100,fixed_filters=filters,bands=BANDS,
        rebalance_sessions=1,symbol_limit=None,production_writes=False,
        source_sha256={str(path.relative_to(ROOT)):sha256(path.read_bytes()).hexdigest() for path in files})
    (args.output/"protocol.json").write_text(json.dumps(protocol,indent=2),encoding="utf-8")
    if args.dataset:
        packet=json.loads(args.dataset.read_text(encoding="utf-8"))
        report=run_manager_backtest(packet,filters=filters,start=args.start,end=args.end,initial_cents=initial,
                                    compare_discipline=args.compare_trade_discipline)
    else:
        report=dict(status="HISTORICAL_UNIVERSE_DATA_REQUIRED",performance=None,protocol=protocol,
            available=dict(catalog=catalog,current_issuers_with_cik=len(ciks),cached_sec_facts=cached["count"],
                captures=captures),
            missing=["Universo histórico amplio con altas, bajas e identificadores desde 2010",
                "Cotizaciones de ejecución, volumen, FX, splits, dividendos y liquidaciones de deslistadas",
                "Fundamentales publicados antes de cada decisión para las empresas del universo"],
            input_fields=["historical_inputs","market","universe_manifest"],
            benchmark_optional=True,
            public_source="https://www.sec.gov/dera/data/financial-statement-data-sets.html",
            public_source_scope="Información contable de emisores SEC desde 2009. Cobertura internacional y precios requieren otras fuentes.")
    path=args.output/"result.json"
    path.write_text(json.dumps(report,indent=2,default=str,allow_nan=False),encoding="utf-8")
    print(json.dumps(dict(status=report["status"],performance=report.get("performance"),output=str(path)),default=str))


if __name__=="__main__":
    main()
