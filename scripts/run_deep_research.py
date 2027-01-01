from finding_alphas.runtime import configure_environment
configure_environment()
import argparse
from datetime import date,datetime,timezone
import json
from pathlib import Path
from finding_alphas.config import Settings
from finding_alphas.services import Services
from finding_alphas.research.deep_research import run_deep_research
from finding_alphas.research.world_validation import validate_dataset


def main():
    parser=argparse.ArgumentParser(description="Macro, joint tails, adaptive screens and 15-year MSCI World audit")
    parser.add_argument("--offline-dataset",type=Path)
    parser.add_argument("--end",type=date.fromisoformat)
    parser.add_argument("--counterfactual",action="store_true",help="Rebuild current rules from dated historical_inputs, outside the live archive")
    parser.add_argument("--policy-file",type=Path,help="JSON filters to hold fixed; otherwise use this account's current filters")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.offline_dataset:
        packet=json.loads(args.offline_dataset.read_text(encoding="utf8"))
        if args.counterfactual:
            from finding_alphas.research.counterfactual import validate_counterfactual
            if args.policy_file:filters=json.loads(args.policy_file.read_text(encoding="utf8"))
            else:
                service=Services(Settings());service.db.pool.open(wait=True)
                try:filters=service.ledger.filters()
                finally:service.db.pool.close()
            result=validate_counterfactual(packet,end=args.end or datetime.now(timezone.utc).date(),filters=filters)
        else:result=validate_dataset(packet,end=args.end or datetime.now(timezone.utc).date())
    else:
        if args.counterfactual:parser.error("--counterfactual requires --offline-dataset with dated historical_inputs")
        service=Services(Settings());service.db.pool.open(wait=True)
        try:result=run_deep_research(service.db,service.providers)
        finally:service.db.pool.close()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str,allow_nan=False),encoding="utf8")
    print(json.dumps(dict(status=result["status"],historical=result.get("historical_validation",{}).get("status"),output=str(args.output))))


if __name__=="__main__":main()
