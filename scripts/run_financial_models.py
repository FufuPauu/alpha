"""Run the installed financial research models; never start a portfolio writer."""
import argparse
import json
from pathlib import Path

from finding_alphas.runtime import configure_environment

configure_environment()


def main():
    from finding_alphas.adapters.financial_models import ENGINES
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engines",nargs="+",choices=ENGINES,default=["qlib","finbert"])
    parser.add_argument("--symbols",nargs="+")
    parser.add_argument("--output",type=Path,default=Path("output/verification/financial-models/latest.json"))
    args=parser.parse_args()
    from finding_alphas.config import Settings
    from finding_alphas.services import Services
    from finding_alphas.research.financial_models import run_financial_models
    from finding_alphas.market_data.models import symbol_key
    services=Services(Settings())
    services.db.pool.open(wait=True)
    try:
        result=run_financial_models(services.db,providers=services.providers,history=services.history,
            engines=args.engines,symbols=[symbol_key(v) for v in args.symbols] if args.symbols else None)
    finally:services.db.close()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str,allow_nan=False),encoding="utf-8")
    print(json.dumps(dict(status=result["status"],observations=result["observations"],
        engines={k:v["status"] for k,v in result["results"].items()},evidence=str(args.output.resolve())),ensure_ascii=False))


if __name__=="__main__":main()
