"""Bounded-memory DCF sampling; the RNG advances instead of restarting rounds."""
import numpy as np
from financial_core.conventions import discount_factors
from financial_core.valuation import fcff, equity_bridge, normalized_terminal_fcff


class DcfSampler:
    def __init__(self, ctx):
        self.ctx, self.rng = ctx, np.random.default_rng(ctx.config.seed)
        corr = np.asarray(ctx.data.get("dcf_correlation", np.eye(4)), dtype=float)
        if corr.shape != (4, 4) or not np.isfinite(corr).all() or not np.allclose(corr,corr.T) or not np.allclose(np.diag(corr),1):
            raise ValueError("DCF correlation requires a finite symmetric 4x4 correlation matrix")
        values, vectors = np.linalg.eigh(corr)
        if values.min() < -1e-10:
            raise ValueError("DCF correlation must be positive semidefinite")
        self.root = vectors@np.diag(np.sqrt(np.maximum(values, 0)))
        self.assumed_correlation=corr.copy()
        self.historical_residuals=None
        if ctx.config.mc_distribution=="historical_bootstrap":
            cal=ctx.data.get("dcf_driver_calibration",{})
            residuals=np.asarray(cal.get("residuals",[]),dtype=float)
            if residuals.ndim!=2 or residuals.shape[1]!=2 or len(residuals)<8 or not np.isfinite(residuals).all():
                raise ValueError("Historical bootstrap requires >=8 paired annual residuals")
            if not isinstance(cal.get("block_length",2),int) or not 1<=cal.get("block_length",2)<=min(len(residuals),20):
                raise ValueError("Historical annual residual block length must be 1..min(observations,20)")
            empirical=np.corrcoef(residuals.T) if (residuals.std(axis=0)>1e-12).all() else np.eye(2)
            if "dcf_correlation" in ctx.data and (np.any(abs(corr[:2,2:])>1e-12) or not np.allclose(corr[:2,:2],empirical,atol=1e-10)):
                raise ValueError("Paired historical bootstrap fixes financial-driver dependence empirically and assumes independence from rate/g shocks; choose normal/student_t for a custom full correlation matrix")
            self.assumed_correlation[:2,:2]=empirical
            self.assumed_correlation[:2,2:]=0.;self.assumed_correlation[2:,:2]=0.
            self.historical_residuals=residuals
        self.drawn = self.rejected = self.clipped = self.max_batch = self.growth_floored = 0

    def draw(self, count):
        m, cfg = self.ctx.assumptions, self.ctx.config
        base, n = self.ctx.results[2].metrics, m.years()
        output = []
        for start in range(0, count, cfg.mc_batch_size):
            size = min(cfg.mc_batch_size, count-start)
            self.max_batch = max(self.max_batch, size)
            z = self.rng.standard_normal((size,4))@self.root.T
            if cfg.mc_distribution == "student_t":
                z *= np.sqrt((cfg.mc_student_df-2)/self.rng.chisquare(cfg.mc_student_df,size))[:,None]
                self.clipped += int(np.any(abs(z)>cfg.mc_shock_cap_sd,axis=1).sum())
                # Persistent growth shocks compound to high powers. Bounding
                # t tails keeps all price moments finite, including 15y models.
                z = np.clip(z,-cfg.mc_shock_cap_sd,cfg.mc_shock_cap_sd)
            raw_growth=np.asarray(m.pad(m.growth,.03))[None,:]+z[:,:1]*cfg.growth_sigma
            growth = np.maximum(raw_growth,-.95)
            margin = np.asarray(m.pad(m.ebit_margin,.18))[None,:]+z[:,1:2]*cfg.margin_sigma
            if cfg.mc_distribution=="historical_bootstrap":
                cal=self.ctx.data.get("dcf_driver_calibration",{})
                residuals=self.historical_residuals
                block=int(cal.get("block_length",2))
                starts=self.rng.integers(0,len(residuals),size=(size,int(np.ceil(n/block))))
                indices=((starts[:,:,None]+np.arange(block))%len(residuals)).reshape(size,-1)[:,:n]
                shocks=residuals[indices]
                persistence=cfg.mc_historical_persistence
                level=residuals[self.rng.integers(0,len(residuals),size=size)]
                weight=np.linspace(1.,0.,n)[None,:]
                shocks=((1-persistence)*shocks*weight[:,:,None]+persistence*level[:,None,:])*cfg.mc_historical_shock_scale
                raw_growth=np.asarray(m.pad(m.growth,.03))[None,:]+shocks[:,:,0]
                growth=np.maximum(raw_growth,-.95)
                margin=np.asarray(m.pad(m.ebit_margin,.18))[None,:]+shocks[:,:,1]
            self.growth_floored+=int(np.any(raw_growth<-.95,axis=1).sum())
            rates, terminal = base["wacc"]+z[:,2]*cfg.wacc_sigma, m.g_terminal+z[:,3]*cfg.terminal_growth_sigma
            valid = (rates>terminal+.001)&(rates>-.9)&(terminal>-.95)
            revenue = m.revenue0*np.cumprod(1+growth,axis=1)
            deferred = m.deferred_revenue0*(1+m.deferred_revenue_growth)**np.arange(1,n+1)
            nwc = revenue*np.asarray(m.pad(m.nwc_forecast or [m.nwc_pct_sales],m.nwc_pct_sales))-deferred
            delta = np.diff(np.column_stack([np.full(size,m.nwc0-m.deferred_revenue0),nwc]),axis=1)
            operating_profit=revenue*margin
            depreciation=revenue*np.asarray(m.pad(m.da_forecast or [m.da_pct_sales],m.da_pct_sales))
            capital_expenditure=revenue*np.asarray(m.pad(m.capex_forecast or [m.capex_pct_sales],m.capex_pct_sales))
            flows = fcff(operating_profit,m.tax_rate,depreciation,capital_expenditure,delta)[valid]
            terminal_flow=normalized_terminal_fcff(operating_profit[:,-1]-np.maximum(operating_profit[:,-1],0.)*m.tax_rate,
                depreciation[:,-1],capital_expenditure[:,-1],nwc[:,-1],terminal)[valid]
            operating_profit=operating_profit[valid]
            rates, terminal = rates[valid], terminal[valid]
            exponents, terminal_time = np.arange(1,n+1,dtype=float), n
            if m.discount.value == "mid_year":
                exponents += m.stub_fraction-1.5
            elif m.discount.value == "stub":
                exponents += m.stub_fraction-1
                terminal_time = m.stub_fraction+n-1
            ev = (flows*discount_factors(rates[:,None],exponents)).sum(axis=1)
            ev += terminal_flow/(rates-terminal)*discount_factors(rates,terminal_time)
            # Reuse the engine's explicit NOL policy path by path: only initial
            # eligible losses, positive EBIT utilization, no immediate refund.
            # Freezing the base PV here overstated some low-EBIT paths and made
            # interest-rate scenarios disagree with deterministic revaluation.
            remaining=np.full(len(rates),m.nol_balance,dtype=float)
            shields=np.zeros_like(operating_profit)
            for year in range(n):
                used=np.minimum(np.maximum(operating_profit[:,year],0.),remaining)
                shields[:,year]=used*m.tax_rate
                remaining-=used
            nol_pv=(shields*discount_factors(rates[:,None],exponents)).sum(axis=1)
            prices = equity_bridge(ev,m.gross_debt,m.cash,m.lease_pv,max(m.unfunded_pension,0),m.minorities,m.associates,nol_pv,m.non_operating_assets)/base["scenarios"]["base"]["diluted_shares"]
            if not np.isfinite(prices).all():
                raise ValueError("Nonfinite Monte Carlo prices; inspect extreme input assumptions")
            self.drawn += size
            self.rejected += size-int(valid.sum())
            output.append(prices)
        return np.concatenate(output) if output else np.empty(0)


def quantile_precision(prices, relative_tolerance):
    """Order-statistic CIs measure numerical sampling error, not forecasting."""
    from scipy.stats import binom
    ordered = np.sort(prices)
    size, scale = len(prices), max(abs(float(prices.mean())),1.)
    rows = {}
    for probability in (.05,.5,.95):
        # K~Bin(n,p): indices L-1 and U bracket the population quantile.
        low, high = binom.ppf([.025,.975],size,probability).astype(int)
        left, right = ordered[max(low-1,0)], ordered[min(high,size-1)]
        half_width = float((right-left)/(2*scale))
        rows[f"p{int(probability*100):02d}"] = dict(low=float(left),high=float(right),relative_half_width=half_width,
            converged=half_width<=relative_tolerance)
    return rows
