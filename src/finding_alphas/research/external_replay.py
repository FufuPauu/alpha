"""One portable, causal close-event experiment for external engines."""
import csv
from io import StringIO

import numpy as np


LOOKBACK = 20
MAX_TEST_SESSIONS = 126


def close_replay(histories, *, through):
    eligible = {s:sorted((d,float(p)) for d,p in history.items() if d<through and np.isfinite(p) and p>0)
                for s,history in histories.items()}
    viable = [s for s in eligible if len(eligible[s])>=LOOKBACK+60]
    if not viable:
        return None
    symbol = min(viable,key=lambda s:(s!="ACWI",-len(eligible[s]),s))
    series = eligible[symbol][-(LOOKBACK+MAX_TEST_SESSIONS):]
    raw = np.asarray([price for _,price in series])
    prices = raw*100/raw[LOOKBACK]
    rows = [dict(session=str(series[i][0]),close_eur=round(float(prices[i]),6),
                 signal_session=str(series[i-1][0]),target_units=int(raw[i-1]>raw[i-LOOKBACK:i].mean()))
            for i in range(LOOKBACK,len(series))]
    return dict(strategy="PREVIOUS_CLOSE_ABOVE_SMA20",symbol=symbol,rows=rows,starting_cash_eur=1000,
                fee_bps=10,basis="EUR_ADJUSTED_CLOSES_NORMALIZED_TO_100",operational=False)


def replay_csv(replay):
    output = StringIO()
    writer = csv.DictWriter(output,fieldnames=["session","close_eur","signal_session","target_units"])
    writer.writeheader()
    writer.writerows(replay["rows"])
    return output.getvalue()
