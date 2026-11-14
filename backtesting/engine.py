"""Causal daily bar research, never a broker execution simulator.

Signal from close(t-1) is executed at close(t), then exposed to close(t+1).
Forward-horizon labels are evaluated separately from one-session portfolio P&L.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from utils.calc_trace import CalcTrace
from utils.math_utils import compute_drawdown


@dataclass(slots=True)
class BacktestResult:
    """Summary of a backtest execution."""

    sharpe: float | None
    annualized_return: float
    max_drawdown: float
    turnover: float
    ic: float | None = None
    n_days: int = 0
    daily_returns: list[float] = field(default_factory=list)
    daily_dates: list[str] = field(default_factory=list)
    sharpe_hac: float | None = None
    annualized_arithmetic_return: float = 0.
    total_cost: float = 0.
    per_asset_gross_pnl: dict[str,float] = field(default_factory=dict)
    assumptions: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class BacktestEngine:
    """Daily cross-sectional backtest with optional linear costs."""

    def run(
        self,
        dataframe: pd.DataFrame,
        *,
        cost_bps: float = 0.0,
        execution_lag: int = 1,
        borrow_bps_per_year: float | None = None,
        annualization: int = 252,
        liquidate_at_end: bool = True,
        tracer: CalcTrace | None = None,
    ) -> BacktestResult:
        if not {"signal","target","symbol","timestamp"}<=set(dataframe):raise KeyError("signal, target, symbol and timestamp required")
        if not np.isfinite(cost_bps) or cost_bps<0:raise ValueError("Finite nonnegative all-in turnover cost required")
        if not isinstance(execution_lag,int) or execution_lag<1:raise ValueError("At least one completed-bar execution lag required")
        if not isinstance(annualization,int) or annualization<1:raise ValueError("Positive annualization required")
        if borrow_bps_per_year is not None and (not np.isfinite(borrow_bps_per_year) or borrow_bps_per_year<0):raise ValueError("Finite nonnegative borrow assumption required")
        empty = BacktestResult(sharpe=None, annualized_return=0.0, max_drawdown=0.0, turnover=0.0)
        if dataframe.empty:
            return empty

        panel = dataframe.copy()
        panel["timestamp"]=pd.to_datetime(panel["timestamp"],utc=True,errors="raise")
        if panel.duplicated(["symbol","timestamp"]).any():raise ValueError("Duplicate symbol/session observations")
        if not np.isfinite(pd.to_numeric(panel["signal"],errors="coerce")).all():raise ValueError("Signals must be finite before backtest")
        if "strategy_return" not in panel and "target_horizon" in panel and (panel.target_horizon!=1).any():
            raise ValueError("Overlapping horizon labels cannot be compounded as daily P&L; provide strategy_return")
        return_column="strategy_return" if "strategy_return" in panel else "target"
        if panel.empty:
            return empty

        grouped = panel.groupby("timestamp", sort=True)
        dates=pd.Series(sorted(panel.timestamp.unique()))
        if annualization==252 and len(dates)>2 and dates.diff().dt.total_seconds().dropna().median()>3*86400:
            raise ValueError("Sparse/weekly bars cannot be annualized as 252 daily sessions")
        daily_pnls: list[float] = []
        daily_dates: list[str] = []
        turnovers: list[float] = []
        prev_weights=pd.Series(dtype=float)
        signal_history=[];total_cost=0.;attribution={};nav=1.
        last_known_return=panel.loc[pd.to_numeric(panel[return_column],errors="coerce").notna(),"timestamp"].max()

        for date, bucket in grouped:
            scores=pd.Series(bucket.signal.to_numpy(float),index=bucket.symbol.astype(str))
            current_returns=pd.Series(pd.to_numeric(bucket[return_column],errors="coerce").to_numpy(float),index=bucket.symbol.astype(str))
            if current_returns.isna().all():
                if date<last_known_return:raise ValueError("Missing complete return session inside history; do not skip suspended/missing observations")
                continue  # unknown forward tail, not a zero-return session
            signal_history.append(scores)
            if len(signal_history)<=execution_lag:
                weights=pd.Series(0.,index=scores.index)
            else:
                known=signal_history[-execution_lag-1]
                centered=known-known.mean()
                gross=float(centered.abs().sum())
                weights=centered/gross if len(known)>=2 and gross>1e-12 else pd.Series(0.,index=known.index)
            held=set(weights[abs(weights)>1e-12].index)
            previous_held=set(prev_weights[abs(prev_weights)>1e-12].index)
            # A position exited at this close needs today's observed close,
            # not tomorrow's return. A missing row cannot justify such an exit.
            unavailable=sorted({name for name in held if name not in current_returns.index or not np.isfinite(current_returns[name])}
                               |{name for name in previous_held if name not in current_returns.index})
            if unavailable:raise ValueError("Missing held-asset return; reconcile delisting/suspension instead of silently dropping: "+", ".join(unavailable))
            asset_returns=current_returns.reindex(weights.index).fillna(0.)
            if (asset_returns<-1).any() or not np.isfinite(asset_returns).all():raise ValueError("Invalid simple equity/ETF returns")
            contribution=weights*asset_returns
            pnl=float(contribution.sum())
            traded=float(weights.subtract(prev_weights,fill_value=0.).abs().sum())
            cost = traded * (cost_bps / 10_000.0)
            end=pd.Timestamp(bucket["return_end"].dropna().max()) if "return_end" in bucket and bucket.return_end.notna().any() else pd.Timestamp(date)+pd.offsets.BDay(1)
            days=max((end-pd.Timestamp(date)).total_seconds()/86400,0.)
            cost+=float(-weights[weights<0].sum())*(borrow_bps_per_year or 0.)/10000*days/365
            net=pnl-cost
            if not np.isfinite(net) or net<=-1:raise ValueError("Research capital exhausted or nonfinite; broker margin/liquidation model is required, no invalid NAV is compounded")
            daily_pnls.append(net)
            daily_dates.append(end.isoformat())
            turnovers.append(traded)
            total_cost+=nav*cost
            for symbol,value in contribution.items():attribution[symbol]=attribution.get(symbol,0.)+nav*float(value)
            nav*=1+net
            prev_weights=weights*(1+asset_returns)/(1+net)

        if not daily_pnls:
            return empty

        if liquidate_at_end and len(prev_weights):
            exit_turnover=float(prev_weights.abs().sum());exit_fraction=exit_turnover*cost_bps/10000
            if exit_fraction>=1:raise ValueError("Terminal liquidation cost exhausts NAV")
            daily_pnls[-1]=(1+daily_pnls[-1])*(1-exit_fraction)-1
            turnovers[-1]+=exit_turnover;total_cost+=nav*exit_fraction
        returns = pd.Series(daily_pnls, dtype=float)
        mean = float(returns.mean())
        std = float(returns.std(ddof=0))
        sharpe = float(mean/std*np.sqrt(annualization)) if std>1e-12 else None
        from financial_core.market_statistics import dependence_adjusted_sharpe
        hac=dependence_adjusted_sharpe(returns.to_numpy(),rf=0.,annualization=annualization) if len(returns)>=3 else {}
        daily_ic=[]
        for _,group in panel.dropna(subset=["signal","target"]).groupby("timestamp"):
            if len(group)>=3 and group.signal.std()>1e-12 and group.target.std()>1e-12:daily_ic.append(float(group.signal.corr(group.target)))
        ic=float(np.mean(daily_ic)) if daily_ic else None
        annual_return=float(np.expm1(np.log1p(returns).mean()*annualization))
        if not np.isfinite(annual_return):raise ValueError("Annualized NAV growth exceeds finite numerical range")
        result = BacktestResult(
            sharpe=sharpe,
            annualized_return=annual_return,
            max_drawdown=compute_drawdown(returns),
            turnover=float(np.mean(turnovers)) if turnovers else 0.0,
            ic=ic,
            n_days=len(returns),
            daily_returns=[float(x) for x in daily_pnls],
            daily_dates=daily_dates,
            sharpe_hac=hac.get("sharpe_hac"),annualized_arithmetic_return=mean*annualization,total_cost=total_cost,
            per_asset_gross_pnl=attribution,
            assumptions=dict(execution_lag_bars=execution_lag,execution="Prior completed-bar signal; trade at next session close; mark close-to-close after execution",
                pnl_return_column=return_column,annualization=annualization,terminal_liquidation=liquidate_at_end,
                pnl_attribution_units="Cumulative gross P&L and total_cost in units of initial NAV=1; their difference reconciles to total net NAV return",
                cost_model="Linear all-in assumed bps on actual weight turnover, including weight drift; not order-book fills",
                borrow_bps_per_year=borrow_bps_per_year,metric_return="Geometric annualized NAV return",drawdown="Daily marked NAV including initial capital; not intraday margin drawdown"),
            warnings=["Daily research only: no liquidity capacity, order queue, limit/partial fills, intraday margin, exchange latency or broker reconciliation.",
                      "Static requested symbols and current-vintage provider data are not a survivorship-free point-in-time universe."]+(["Borrow fees/locates/dividend-in-lieu/funding are not observed; net performance is conditional on explicit cost assumptions."] if borrow_bps_per_year is None else []),
        )
        if tracer is not None:
            tracer.record(
                "backtest",
                "Backtest cross-sectional (z-score / gross, costes lineales)",
                sharpe=result.sharpe,
                annualized_return=result.annualized_return,
                max_drawdown=result.max_drawdown,
                turnover=result.turnover,
                ic=result.ic,
                n_days=result.n_days,
                cost_bps=cost_bps,
            )
        return result
