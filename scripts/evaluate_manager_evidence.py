"""Read-only evaluation of the current frozen evidence; never submit orders."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from finding_alphas.config import Settings
from finding_alphas.db import Database
from finding_alphas.research.outcomes import evaluate_archive


def main():
    sys.stdout.reconfigure(encoding="utf-8",errors="replace")
    settings = Settings()
    cutoff = datetime.now(timezone.utc)
    db = Database(settings)
    # Open the pool without applying migrations: this command remains read-only.
    db.pool.open(wait=True)
    try:
        result = evaluate_archive(db,as_of=cutoff)
    finally:
        db.close()
    output = Path(__file__).resolve().parents[1]/"output"/"verification"/cutoff.strftime("%Y%m%dT%H%M%SZ")
    output.mkdir(parents=True,exist_ok=True)
    path = output/"forward-evaluation.json"
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k not in {"outcomes","limitations","cohorts","portfolio"}},ensure_ascii=False,indent=2,default=str))
    print("Evidence:",path)


if __name__=="__main__":
    main()
