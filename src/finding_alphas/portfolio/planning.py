"""Three-stage convex planning in coherent return/risk horizons.

Only approved forecasts enable this planner. The existing heuristic policy is
retained as a labelled fallback when economic predictions are unavailable.
"""
import numpy as np
from scipy.optimize import Bounds,LinearConstraint,minimize

from .allocation import MAX_EQUITY_WEIGHT,INDIVIDUAL_LIMIT,TOTAL_TURNOVER,factor_limits
from .policy import REGION_LIMITS,STYLE_LIMITS
from .adaptive_risk import black_litterman,conditional_scenarios


PLANNER_VERSION = "three-stage-economic-mpc-1"


def execution_drag(unit_eur,notional_eur,daily_turnover_eur,annual_volatility, *, spread_bps=10):
    """Spread + fee + square-root participation reference; inputs remain assumptions."""
    if min(unit_eur,notional_eur,daily_turnover_eur) <= 0 or annual_volatility < 0:
        raise ValueError("Presupuesto de ejecución fuera de dominio.")
    participation = notional_eur/daily_turnover_eur
    impact = .5*(annual_volatility/np.sqrt(252))*np.sqrt(participation)
    fee = max(.50,notional_eur*.001)/notional_eur
    return dict(fraction=float(spread_bps/10000+impact+fee),participation=float(participation),
        market_impact_reference=float(impact),spread_bps=spread_bps,
        interpretation="Referencia de costes con coeficiente de impacto supuesto; pendiente de calibración con ejecuciones")


def plan_sequence(assets,returns,forecasts, *, equity_target=None,turnover_budget=TOTAL_TURNOVER,
                  regime=None,stages=3,stage_sessions=21,costs=None,blocked=False,research_only=False,
                  market_caps=None,risk_free_horizon=0.,equity_cap=1.):
    n = len(assets)
    base = dict(version=PLANNER_VERSION,status="NO_APPROVED_FORECAST",stages=stages,
                stage_sessions=stage_sessions,weights={},sequence=[],alternatives=[])
    if not n or blocked:
        return base | dict(status="PORTFOLIO_GUARD" if blocked else base["status"])
    predictions = [forecasts.get(a.symbol,{}).get("horizons",{}).get(str(stage_sessions)) for a in assets]
    allowed_states={"APPROVED","SHADOW"} if research_only else {"APPROVED"}
    approved = [bool(p and p.get("approval_state") in allowed_states) for p in predictions]
    movable = [known for asset, known in zip(assets, approved) if not asset.fixed]
    if not movable or not all(movable):
        return base
    if stages != 3 or stage_sessions != 21:
        raise ValueError("El planificador usa tres etapas de 21 sesiones.")
    conditional,diagnostic = conditional_scenarios(returns)
    covariance = np.asarray(diagnostic["covariance_daily"])*stage_sessions
    scales = np.asarray(diagnostic["volatility_scale"])
    covariance *= np.outer(scales,scales)
    from finding_alphas.research.quant_statistics import rmt_covariance
    from finding_alphas.research.quant_execution import fractional_kelly
    rmt=rmt_covariance(returns)
    rmt_matrix=np.asarray(rmt["covariance"])*stage_sessions*np.outer(scales,scales)
    # A fixed holding's return adds a constant to the objective. Its covariance
    # still matters for every proposed addition or reduction.
    first_mu = np.array([p["mean_total_return"]-1.64*p["parameter_standard_error"] if known else 0.
                         for p, known in zip(predictions, approved)])
    equilibrium = None
    if market_caps is not None and all(approved):
        views = np.array([p["mean_total_return"]-risk_free_horizon for p in predictions])
        errors = np.array([max(.005, p["parameter_standard_error"]) for p in predictions])
        first_mu, covariance, equilibrium = black_litterman(covariance, market_caps, views, errors)
        first_mu += risk_free_horizon
    mu = np.tile(first_mu,(stages,1))
    term_structure=[]
    for i,asset in enumerate(assets):
        longer=forecasts.get(asset.symbol,{}).get("horizons",{}).get("63")
        if longer and longer.get("approval_state") in allowed_states:
            cumulative=longer["mean_total_return"]-1.64*longer["parameter_standard_error"]
            incremental=np.sqrt(max(.01,1+cumulative)/max(.01,1+first_mu[i]))-1
            mu[1:,i]=incremental
            term_structure.append(asset.symbol)
    # Confidence and nonstationarity reduce the forecast, rather than increasing
    # leverage to compensate for an uncertain model.
    change = float((regime or {}).get("change_probability",0))
    mu *= max(.25,1-change)
    if not np.isfinite(mu).all() or not np.isfinite(covariance).all():
        return base | dict(status="INVALID_FORECAST")
    old = np.array([a.weight for a in assets])
    centered=conditional-conditional.mean(axis=0)
    kelly=[];kelly_caps=[]
    for stage_mu in mu:
        scenario_drift=np.expm1(np.log1p(np.maximum(-.9,stage_mu))/stage_sessions)
        sizing=fractional_kelly(np.maximum(-.99,centered+scenario_drift),fraction=.25,
            caps=[a.limit for a in assets],total_cap=MAX_EQUITY_WEIGHT)
        kelly.append(sizing);kelly_caps.append(sizing.get("weights",[a.limit for a in assets]))
    drag = np.array([max(.001,(costs or {}).get(a.symbol,.003)) for a in assets])
    risk_aversion = 4*(1+change)
    # Variables w[k,i] and absolute changes t[k,i], both in fractions of net NAV.
    width = 2*stages*n
    rows,lower,upper = [],[],[]
    def constraint(row,lo=-np.inf,hi=np.inf):
        rows.append(row);lower.append(lo);upper.append(hi)
    for k in range(stages):
        for i in range(n):
            row = np.zeros(width);row[k*n+i]=1;row[stages*n+k*n+i]=-1
            if k:
                row[(k-1)*n+i]=-1
            constraint(row,hi=old[i] if not k else 0)
            row = np.zeros(width);row[k*n+i]=-1;row[stages*n+k*n+i]=-1
            if k:
                row[(k-1)*n+i]=1
            constraint(row,hi=-old[i] if not k else 0)
        groups = [(np.ones(n),MAX_EQUITY_WEIGHT*equity_cap)]
        groups += [(np.array([a.region==key for a in assets]),cap) for key,cap in REGION_LIMITS.items()]
        groups += [(np.array([a.style==key for a in assets]),cap) for key,cap in STYLE_LIMITS.items()]
        groups += factor_limits(assets)
        for mask,cap in groups:
            row = np.zeros(width);row[k*n:(k+1)*n]=mask
            fixed = sum(a.weight*component for a,component in zip(assets,mask) if a.fixed)
            constraint(row,hi=max(cap,fixed))
        row = np.zeros(width);row[stages*n+k*n:stages*n+(k+1)*n]=1
        constraint(row,hi=max(0,turnover_budget))
    if equity_target is not None:
        row = np.zeros(width);row[:n]=1
        constraint(row,lo=min(MAX_EQUITY_WEIGHT,max(0,equity_target)))
    bounds_low,bounds_high = [],[]
    for k in range(stages):
        for i,a in enumerate(assets):
            bounds_low.append(a.weight if a.fixed else min(a.minimum,a.limit))
            bounds_high.append(a.weight if a.fixed else min(INDIVIDUAL_LIMIT,a.limit,max(a.weight,kelly_caps[k][i])))
    bounds_low += [0.]*(stages*n)
    bounds_high += [np.inf]*(stages*n)
    constraints = LinearConstraint(np.asarray(rows),np.asarray(lower),np.asarray(upper))
    def objective(z):
        weights=z[:stages*n].reshape(stages,n)
        changes=z[stages*n:].reshape(stages,n)
        return float(sum(-forecast@w+.5*risk_aversion*max(w@covariance@w,w@rmt_matrix@w)+drag@t
                         for w,t,forecast in zip(weights,changes,mu)))
    def gradient(z):
        weights=z[:stages*n].reshape(stages,n)
        return np.r_[np.concatenate([-forecast+risk_aversion*(covariance if w@covariance@w>=w@rmt_matrix@w else rmt_matrix)@w
            for forecast,w in zip(mu,weights)]),np.tile(drag,stages)]
    initial = np.r_[np.tile(old,stages),np.zeros(stages*n)]
    def solve(first_upper=None,first_equal=None):
        lo,hi=np.array(bounds_low),np.array(bounds_high)
        if first_upper is not None:
            hi[:n]=np.minimum(hi[:n],first_upper)
        if first_equal is not None:
            lo[:n]=np.maximum(lo[:n],first_equal)
            hi[:n]=np.minimum(hi[:n],first_equal)
        if (lo>hi+1e-10).any():
            return None
        solution=minimize(objective,np.clip(initial,lo,hi),jac=gradient,method="SLSQP",
            bounds=Bounds(lo,hi),constraints=constraints,options={"maxiter":180,"ftol":1e-10})
        if not solution.success or not np.isfinite(solution.x).all():
            return None
        check=np.asarray(rows)@solution.x
        if ((check<np.asarray(lower)-1e-6)|(check>np.asarray(upper)+1e-6)).any():
            return None
        return solution
    best=solve()
    if best is None:
        return base | dict(status="NO_FEASIBLE_MULTIPERIOD_PLAN")
    sequence=best.x[:stages*n].reshape(stages,n)
    alternatives=[]
    for name,solution in (("WAIT_FIRST_STAGE",solve(first_equal=old)),
                          ("PARTIAL_ENTRY",solve(first_upper=old+.5*np.maximum(0,sequence[0]-old)))):
        alternatives.append(dict(action=name,status="FEASIBLE" if solution is not None else "INFEASIBLE",
            objective=float(solution.fun) if solution is not None else None,
            utility_gap=float(solution.fun-best.fun) if solution is not None else None))
    return base | dict(status="PLANNED",weights={a.symbol:float(w) for a,w in zip(assets,sequence[0])},
        research_only=research_only,
        sequence=[{a.symbol:float(w) for a,w in zip(assets,stage)} for stage in sequence],
        alternatives=alternatives,objective=float(best.fun),forecast_sessions=stage_sessions,
        units="Retorno total y varianza del mismo horizonte de 21 intervalos; costes por operación",
        risk_aversion=risk_aversion,forecast_discount=max(.25,1-change),
        sizing=kelly,risk_variants=["LEDOIT_WOLF","MARCHENKO_PASTUR_RMT"],
        black_litterman=dict(equilibrium=equilibrium.tolist(), expected_total_returns=first_mu.tolist(),
            posterior_covariance=covariance.tolist(), market_weights="Capitalización del universo candidato",
            risk_free_horizon=risk_free_horizon) if equilibrium is not None else None,
        term_structure_symbols=term_structure,
        interpretation="Control predictivo convexo; ejecuta solo la primera etapa y vuelve a resolver con nueva información")
