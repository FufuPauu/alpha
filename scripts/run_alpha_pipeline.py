"""Evaluate the four alpha layers; never starts a portfolio writer or external broker."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path

from finding_alphas.runtime import configure_environment

configure_environment()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget",type=int,choices=[32,64,128,256],default=128)
    parser.add_argument("--no-graph",action="store_true")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    from finding_alphas.config import Settings
    from finding_alphas.db import Database
    from finding_alphas.research.alpha_pipeline import run_alpha_pipeline
    db=Database(Settings());db.pool.open(wait=True)
    try:
        result=run_alpha_pipeline(db,budget=args.budget,graph=not args.no_graph)
    finally:
        db.close()
    stamp=datetime.now(timezone.utc)
    target=args.output or Path(__file__).resolve().parents[1]/"output"/"verification"/stamp.strftime("%Y%m%dT%H%M%SZ")/"alpha-pipeline.json"
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    discovery=result.get("layers",{}).get("discovery",{})
    print(json.dumps(dict(evidence=str(target.resolve()),status=result["status"],observations=result["observations"],
        assets=len(result["symbols"]),formulas=discovery.get("evaluated",0),survivors=discovery.get("survivors",0),
        operational=result["operational"])))


if __name__=="__main__":
    main()
