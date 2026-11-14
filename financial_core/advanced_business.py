"""Explicit-input advanced diagnostics; no inferred demand elasticity or default odds."""
import numpy as np
from datetime import datetime
from scipy.stats import t as student_t

FACTOR_NAMES=['Mkt-RF','SMB','HML','RMW','CMA','MOM']

def factor_regression(returns,factors,rf,*,dates,names,currency='USD',frequency='monthly',lags=3):
    y=np.asarray(returns,float);x=np.asarray(factors,float);cash=np.asarray(rf,float)
    if names!=FACTOR_NAMES or currency!='USD' or frequency!='monthly':raise ValueError('FF5+MOM requires declared USD monthly total returns and the six ordered factor names')
    if x.shape!=(len(y),6) or cash.shape!=y.shape or len(y)<60 or not all(np.isfinite(v).all() for v in (x,y,cash)):raise ValueError('At least 60 aligned finite monthly observations required')
    if (y<-1).any() or (cash<=-1).any():raise ValueError('Impossible simple equity or cash returns')
    months=[datetime.fromisoformat(str(v)[:10]) for v in dates]
    keys=[d.year*12+d.month for d in months];now=datetime.now()
    if len(keys)!=len(y) or any(b-a!=1 for a,b in zip(keys,keys[1:])) or max(keys)>=now.year*12+now.month:raise ValueError('Consecutive completed monthly observations, without duplicates/future dates, required')
    if not isinstance(lags,int) or isinstance(lags,bool) or not 0<=lags<len(y)-7:raise ValueError('Invalid HAC bandwidth')
    design=np.column_stack([np.ones(len(y)),x])
    if np.linalg.matrix_rank(design)<7 or np.linalg.cond(design)>1e8:raise ValueError('Factor design is rank deficient or ill conditioned')
    excess=y-cash;coef=np.linalg.lstsq(design,excess,rcond=None)[0];residual=excess-design@coef
    bread=np.linalg.inv(design.T@design);u=design*residual[:,None];meat=u.T@u
    for lag in range(1,lags+1):
        term=u[lag:].T@u[:-lag];meat+=(1-lag/(lags+1))*(term+term.T)
    cov=bread@meat@bread*len(y)/(len(y)-7);se=np.sqrt(np.maximum(np.diag(cov),0))
    tstat=coef[0]/se[0] if se[0]>1e-15 else None
    return dict(alpha_monthly=float(coef[0]),alpha_arithmetic_annual=float(coef[0]*12),betas=coef[1:].tolist(),alpha_hac_se=float(se[0]),alpha_t=float(tstat) if tstat is not None else None,alpha_p_two_sided=float(2*student_t.sf(abs(tstat),len(y)-7)) if tstat is not None else None,
        observations=len(y),lags=lags,residual_monthly_vol=float(np.std(residual,ddof=7)),definition='OLS on already aligned USD monthly total returns minus supplied monthly RF; Bartlett HAC with finite-sample correction. Descriptive attribution, no out-of-sample proof or genuine causal alpha.')

def operating_leverage(revenue,ebit):
    r=np.asarray(revenue,float);e=np.asarray(ebit,float)
    if r.shape!=e.shape or r.ndim!=1 or len(r)<12 or not np.isfinite(r).all() or not np.isfinite(e).all() or (r<=0).any():raise ValueError('At least 12 paired consecutive quarterly observations with positive revenue required')
    if (e<=1e-8).any():raise ValueError('Nonpositive or near-zero EBIT makes percentage leverage economically uninterpretable; use a level-based loss model')
    sales=r[4:]/r[:-4]-1;profit=e[4:]/e[:-4]-1
    if np.std(sales)<1e-6:raise ValueError('Insufficient sales variation')
    design=np.column_stack([np.ones(len(sales)),sales]);fit=np.linalg.lstsq(design,profit,rcond=None)[0]
    return dict(intercept=float(fit[0]),slope=float(fit[1]),observations=len(sales),definition='Quarterly YoY EBIT-change regression on revenue change. Overlapping annual intervals; descriptive DOL, not price-demand elasticity or an exact causal response.')

def covenant_stress(*,revenue,variable_cost_ratio,fixed_cost,da,debt,cash,interest,floating_fraction,max_leverage,min_coverage):
    values=[revenue,variable_cost_ratio,fixed_cost,da,debt,cash,interest,floating_fraction,max_leverage,min_coverage]
    if any(isinstance(v,(bool,np.bool_)) for v in values):raise ValueError('Boolean flags cannot be used as financial amounts or ratios')
    if not np.isfinite(values).all() or revenue<=0 or not 0<=variable_cost_ratio<=1 or not 0<=floating_fraction<=1 or min(fixed_cost,da,debt,cash,interest)<0 or min(max_leverage,min_coverage)<=0:raise ValueError('Valid finite operating assumptions and actual covenant limits required')
    def evaluate(shock):
        ebitda=revenue*(1+shock)*(1-variable_cost_ratio)-fixed_cost
        expense=interest+.03*debt*floating_fraction;ebit=ebitda-da
        lev=(debt-cash)/ebitda if ebitda>0 else None;cover=ebit/expense if expense>0 else None
        breached=ebitda<=0 or lev is not None and lev>max_leverage or cover is not None and cover<min_coverage
        return dict(revenue_shock=shock,ebitda=ebitda,ebit=ebit,interest=expense,net_debt_ebitda=lev,interest_coverage=cover,breach=bool(breached))
    grid=[evaluate(float(v)) for v in np.linspace(0,-.8,801)]
    return dict(joint_shock=evaluate(-.2),first_grid_breach=next((v for v in grid if v['breach']),None),resolution=.001,definition='Revenue -20% and +300bp on declared floating debt. Model assumes net-debt/EBITDA and EBIT/interest covenants; other contractual definitions require another model. Grid crossing at 0.1 percentage-point revenue resolution, not an exact default boundary.')
