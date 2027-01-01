"""Run research without a portfolio worker; or replay a supplied offline dataset."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path

from finding_alphas.runtime import configure_environment

configure_environment()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-dataset",type=Path,help="JSON con snapshots, market y benchmark; no escribe en la base.")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    stamp=datetime.now(timezone.utc)
    if args.offline_dataset:
        from finding_alphas.portfolio.replay import replay_manager
        from finding_alphas.research.alphas import digest
        packet=json.loads(args.offline_dataset.read_text(encoding="utf-8"))
        result=replay_manager(packet["snapshots"],packet["market"],benchmark=packet.get("benchmark"),
            start=packet.get("start"),end=packet.get("end"),initial_cents=packet.get("initial_cents",2_500_000),
            universe_verified=packet.get("universe_verified",False))
        result["dataset_sha256"]=digest(packet)
        result["mode"]="OFFLINE_REPLAY_NO_MODEL_PUBLICATION"
    else:
        from finding_alphas.config import Settings
        from finding_alphas.db import Database
        from finding_alphas.research.autonomy import run_research
        db=Database(Settings())
        # Open without migrations or a worker. Only research configuration,
        # trial manifests and model artifacts are written by run_research.
        db.pool.open(wait=True)
        try:
            result=run_research(db,as_of=stamp)
        finally:
            db.close()
    target=args.output or Path(__file__).resolve().parents[1]/"output"/"verification"/stamp.strftime("%Y%m%dT%H%M%SZ")/"quant-research.json"
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str,allow_nan=False),encoding="utf-8")
    print(json.dumps(dict(status=result["status"],evidence=str(target.resolve()),
        approved_models=result.get("approved_models"),total_trials=result.get("total_trials_counted")),ensure_ascii=False))


if __name__=="__main__":
    main()
