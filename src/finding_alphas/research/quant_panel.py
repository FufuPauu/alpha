"""Bounded alignment of observed closes without filling missing market sessions."""
from math import isfinite

import numpy as np


def common_panel(histories, *, through, max_assets=32, minimum_days=240, max_days=512):
    candidates = {symbol:{day:float(price) for day,price in prices.items()
                          if day<through and price is not None and isfinite(price) and price>0}
                  for symbol,prices in histories.items()}
    ranked = [s for s in sorted(candidates,key=lambda s:(-len(candidates[s]),s))
              if len(candidates[s])>=minimum_days][:64]
    best_symbols, best_days = [], set()
    for seed in ranked[:8]:
        days = set(candidates[seed])
        symbols = [seed]
        for symbol in ranked:
            if len(symbols)>=max_assets:
                break
            if symbol==seed:
                continue
            overlap = days & candidates[symbol].keys()
            if len(overlap)>=minimum_days:
                symbols.append(symbol)
                days=overlap
        if (len(symbols),len(days))>(len(best_symbols),len(best_days)):
            best_symbols,best_days = symbols,days
    symbols = sorted(best_symbols)
    days = sorted(best_days)[-max_days:]
    if not days:
        return symbols, days, np.empty((0,0)), "NO_COMMON_PANEL"
    try:
        import polars as pl
    except ImportError:
        values = np.asarray([[candidates[symbol][day] for symbol in symbols] for day in days])
        return symbols,days,values,"NUMPY_FALLBACK"
    # Keep the canonical date order and avoid a join on any data after the cutoff.
    panel = pl.LazyFrame({"session":days})
    columns = [f"asset_{i}" for i in range(len(symbols))]
    for symbol,column in zip(symbols,columns):
        data = candidates[symbol]
        panel = panel.join(pl.LazyFrame({"session":list(data),column:list(data.values())}),on="session",how="inner")
    aligned = panel.sort("session").select(columns).collect()
    return symbols,days,aligned.to_numpy(),"POLARS_LAZY"
