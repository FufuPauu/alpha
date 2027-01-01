"""Evaluate the calibration on the saved public trial's restricted survivor sample."""
import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import gzip
import json
from pathlib import Path

from finding_alphas.runtime import configure_environment

configure_environment()

import numpy as np

from finding_alphas.research.alphas import alpha_manifest, digest
from finding_alphas.research.cross_section import fit_cross_section


def evaluate(trial, as_of, *, horizon, threshold):
    snapshots = defaultdict(dict)
    with gzip.open(trial/"reconstructed-signals.jsonl.gz","rt",encoding="utf-8") as saved:
        for line in saved:
            s = json.loads(line)
            stamp = s["selection_evidence"]["available_at"]
            snapshots[s["symbol"]][stamp[:10]] = alpha_manifest(s,stamp)
    inputs = trial/"inputs"
    rates = json.loads((inputs/"USD-EUR.json").read_text(encoding="utf-8"))["rates"]
    fx_days = sorted(rates)
    rows = []
    for symbol, dossier in sorted(snapshots.items()):
        published = sorted(dossier)
        packet = json.loads((inputs/f"{symbol}.chart.json").read_text(encoding="utf-8"))
        bars = []
        for day, bar in sorted(packet["bars"].items()):
            i=bisect_left(fx_days,day)-1
            if i>=0 and bar.get("adjusted") and day<str(as_of.date()):
                bars.append((day,bar["adjusted"]*rates[fx_days[i]],bar["adjusted"]))
        local=np.array([bar[2] for bar in bars])
        sector=dossier[published[0]]["sector"]
        for i,(day,_,_) in enumerate(bars):
            j=bisect_right(published,day)-1
            if i<252 or i+1+horizon>=len(bars):
                continue
            timely = j>=0 and (date.fromisoformat(day)-date.fromisoformat(published[j])).days<=90
            values = dict(dossier[published[j]]["values"]) if timely else {}
            history=local[i-252:i+1]
            values.update({f"momentum_{k}":float(local[i]/local[i-k]-1) for k in (20,63,252)})
            values.update(volatility=float(np.std(history[1:]/history[:-1]-1,ddof=1)*np.sqrt(252)),
                          drawdown=float(1-local[i]/np.max(history)))
            manifest=dict(sector=sector,available_at=day+"T23:59:59+00:00",values=values)
            # The snapshot is available after the decision-day close. Both entry
            # and exit are measured at subsequent closes in the same EUR basis.
            exit_day, exit_price,_=bars[i+1+horizon]
            gross=exit_price/bars[i+1][1]-1
            rows.append(dict(symbol=symbol,entry=day,exit=exit_day,gross_return=gross,net_return=gross-.004,alpha=manifest))
    model=fit_cross_section(rows,as_of=as_of,horizon=horizon,threshold=threshold,inputs_verified=False)
    return model | dict(source=str(trial), dataset_id=digest(rows), symbols=sorted(snapshots),
        scope="PUBLIC_SURVIVOR_SAMPLE_SHADOW", assumed_round_trip_cost=.004,
        entry="NEXT_CLOSE", oldest_dossier_days=90, has_ohlc_for_atr=False,
        membership="STATIC_SURVIVORS_AND_FIXED_SECTOR; portfolio evidence remains unverified")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--as-of",type=date.fromisoformat,required=True)
    parser.add_argument("--horizon",type=int,default=21)
    parser.add_argument("--threshold",type=float,default=.02)
    args=parser.parse_args()
    result=evaluate(args.trial,datetime.combine(args.as_of,datetime.min.time(),timezone.utc),
                    horizon=args.horizon,threshold=args.threshold)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({k:result.get(k) for k in ("status","observations","outer_test_observations","brier","brier_baseline","rank_ic","gates","pbo")},indent=2))


if __name__=="__main__":
    main()
