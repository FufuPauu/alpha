"""Run registered quant research without starting or instructing the portfolio worker."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path

from finding_alphas.runtime import configure_environment

configure_environment()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-neural",action="store_true")
    parser.add_argument("--events",type=Path,help="JSON con times, end_time y provenance.kind TRADE_TICKS u ORDER_BOOK_EVENTS.")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    from finding_alphas.config import Settings
    from finding_alphas.db import Database
    from finding_alphas.research.quant_mode import run_quant_mode
    events=json.loads(args.events.read_text(encoding="utf-8")) if args.events else None
    db=Database(Settings());db.pool.open(wait=True)
    try:
        result=run_quant_mode(db,neural=not args.no_neural,event_packet=events)
    finally:
        db.close()
    at=datetime.now(timezone.utc)
    target=args.output or Path(__file__).resolve().parents[1]/"output"/"verification"/at.strftime("%Y%m%dT%H%M%SZ")/"quant-mode.json"
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    print(json.dumps(dict(evidence=str(target.resolve()),status=result["status"],observations=result["observations"],
        assets=len(result["symbols"]),methods={k:v.get("status") for k,v in result["methods"].items()})))


if __name__=="__main__":
    main()
