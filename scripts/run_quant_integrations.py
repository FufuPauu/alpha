"""Run bounded external research diagnostics; cannot write orders."""
from finding_alphas.runtime import configure_environment
configure_environment()
import argparse
import json
from pathlib import Path
from finding_alphas.config import Settings
from finding_alphas.db import Database
from finding_alphas.research.integrations import run_integrations


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--finrl",action="store_true")
    parser.add_argument("--tradingview-symbol")
    parser.add_argument("--book-symbol")
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    db=Database(Settings());db.pool.open(wait=True)
    try:
        result=run_integrations(db,finrl=args.finrl,tradingview_symbol=args.tradingview_symbol,book_symbol=args.book_symbol)
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps(dict(output=str(args.output),status=result["status"],
            engines={k:result[k]["status"] for k in ("gs_quant","finrl","tradingview","orderbook")})))
    finally:db.pool.close()


if __name__=="__main__":main()
