"""Alpha decay and stability utilities."""

from __future__ import annotations

import pandas as pd
import numpy as np

class AlphaDecayAnalyzer:
    """Describe cross-sectional IC by horizon without claiming a decay half-life."""

    def analyze(self, dataframe: pd.DataFrame, *, lookback: int = 10) -> dict:
        """Return a descriptive IC curve; no decay rate is fitted."""

        if "signal" not in dataframe.columns:
            raise KeyError("signal")
        if not {"symbol","timestamp","target"}<=set(dataframe):raise KeyError("symbol, timestamp and target required")
        if dataframe.duplicated(["symbol","timestamp"]).any():raise ValueError("Duplicate cross-sectional observations")
        def daily_ic(frame,column):
            values=[]
            for _,group in frame.dropna(subset=["signal",column]).groupby("timestamp",sort=True):
                if len(group)>=3 and group.signal.std()>1e-12 and group[column].std()>1e-12:
                    value=float(group.signal.corr(group[column]))
                    if np.isfinite(value):values.append(value)
            return values
        values=daily_ic(dataframe,"target")
        curve=[]
        if "close" in dataframe:
            ordered=dataframe.sort_values(["symbol","timestamp"]).copy()
            for horizon in (1,5,10,20):
                ordered["lag_target"]=ordered.groupby("symbol").close.transform(lambda s:s.shift(-horizon)/s-1.)
                sample=daily_ic(ordered,"lag_target")
                curve.append(dict(horizon_sessions=horizon,mean_ic=float(np.mean(sample)) if sample else None,independent_dates=len(sample)))
        return dict(ic=float(np.mean(values)) if values else None,decay_rate=None,
                    ic_instability=float(pd.Series(values).diff().abs().mean()) if len(values)>1 else None,
                    ic_dates=len(values),horizon_ic=curve,
                    definition="Mean within-date cross-sectional Pearson IC, minimum three nonconstant names. Horizon curve is descriptive; no fitted alpha half-life or external predictive validation.",
                    qualification="An absolute change in rolling correlation is instability, not an alpha decay rate. No forecast skill is certified.")
