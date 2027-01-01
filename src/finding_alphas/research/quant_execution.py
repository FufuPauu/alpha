"""Fractional growth sizing, impact scheduling and genuine-event intensity research."""
import numpy as np
from scipy.optimize import Bounds,LinearConstraint,minimize


def fractional_kelly(scenarios, *, fraction=.25,caps=None,total_cap=.95):
    x=np.asarray(scenarios,dtype=float)
    if (x.ndim!=2 or len(x)<80 or not x.shape[1] or not np.isfinite(x).all()
            or (x<=-1).any() or not 0<fraction<=.5 or not 0<total_cap<=1):
        raise ValueError("Escenarios Kelly fuera de dominio.")
    n=x.shape[1]
    final_caps=np.minimum(.155,np.asarray(caps if caps is not None else [.155]*n,dtype=float))
    if final_caps.shape!=(n,) or not np.isfinite(final_caps).all() or (final_caps<0).any():
        raise ValueError("Límites Kelly inválidos.")
    upper=final_caps/fraction
    def objective(w):
        wealth=1+x@w
        return -float(np.log(np.maximum(wealth,1e-12)).mean())
    def gradient(w):
        return -(x/np.maximum(1e-8,1+x@w)[:,None]).mean(axis=0)
    solution=minimize(objective,np.zeros(n),jac=gradient,method="SLSQP",bounds=Bounds(np.zeros(n),upper),
        constraints=[LinearConstraint(np.ones((1,n)),0,total_cap/fraction),
                     LinearConstraint(x,-.99,np.inf)],options={"ftol":1e-10,"maxiter":150})
    if not solution.success:
        return dict(status="NO_KELLY_SOLUTION")
    weights=np.maximum(0,solution.x)*fraction
    return dict(status="SCENARIO_SIZING_REFERENCE",weights=weights.tolist(),fraction=fraction,
        full_constrained_weights=solution.x.tolist(),empirical_log_growth=float(-objective(weights)),
        full_reference_is_hypothetical=True,final_exposure=float(weights.sum()),
        interpretation="Kelly fraccional restringido a escenarios; medias históricas no son probabilidades calibradas ni autorización de compra")


def almgren_chriss(quantity, *, intervals=12,horizon=1.,volatility=.02,temporary_impact=1e-5,
                   risk_aversion=1e-5,max_slice=None,unit_eur=None,minimum_ticket_eur=550.):
    if (not isinstance(quantity,int) or quantity<=0 or not 1<=intervals<=128 or horizon<=0
            or volatility<0 or temporary_impact<=0 or risk_aversion<0):
        raise ValueError("Orden Almgren-Chriss fuera de dominio.")
    if unit_eur and quantity*unit_eur<2*minimum_ticket_eur:
        return dict(status="SINGLE_TICKET",slices=[quantity],reason="Splitting would violate the existing minimum purchase ticket")
    minimum_units=max(1,int(np.ceil(minimum_ticket_eur/unit_eur))) if unit_eur else 0
    if minimum_units:
        intervals=min(intervals,max(1,quantity//minimum_units))
    dt=horizon/intervals
    # q[k] is the traded amount; remaining inventory is Q-cumsum(q).
    remaining=np.tril(np.ones((intervals,intervals)))
    def objective(q):
        inventory=quantity-remaining@q
        return temporary_impact*(q@q)/dt+risk_aversion*volatility**2*(inventory@inventory)*dt
    def gradient(q):
        inventory=quantity-remaining@q
        return 2*temporary_impact*q/dt-2*risk_aversion*volatility**2*dt*(remaining.T@inventory)
    upper=quantity if max_slice is None else int(max_slice)
    if upper*intervals<quantity or upper<=0:
        return dict(status="INSUFFICIENT_SCHEDULE_CAPACITY",slices=[])
    if minimum_units and upper<minimum_units:
        return dict(status="INSUFFICIENT_TICKET_SLICE_CAPACITY",slices=[])
    solution=minimize(objective,np.full(intervals,quantity/intervals),jac=gradient,method="SLSQP",
        bounds=Bounds(np.full(intervals,minimum_units),np.full(intervals,upper)),
        constraints=LinearConstraint(np.ones((1,intervals)),quantity,quantity),options={"ftol":1e-9,"maxiter":150})
    if not solution.success:
        return dict(status="NO_EXECUTION_SCHEDULE",slices=[])
    units=np.floor(solution.x+1e-9).astype(int)
    remainder=quantity-int(units.sum())
    for i in np.argsort(-(solution.x-units)):
        if remainder<=0:
            break
        if units[i]<upper:
            units[i]+=1;remainder-=1
    if remainder or int(units.sum())!=quantity:
        return dict(status="INTEGER_SCHEDULE_FAILED",slices=[])
    return dict(status="RESEARCH_SCHEDULE",slices=units.tolist(),remaining_inventory=(quantity-np.cumsum(units)).tolist(),
        horizon=horizon,intervals=intervals,objective=float(objective(units.astype(float))),
        executable=False,execution_blocker="NO_VERIFIED_INTRADAY_VOLUME_OR_LEVEL2_FEED",
        interpretation="Trayectoria de impacto temporal lineal y riesgo de inventario con parámetros supuestos; no ejecuta subórdenes")


def hawkes_exponential(event_times, *, end_time=None,provenance=None):
    if not provenance or provenance.get("kind") not in {"TRADE_TICKS","ORDER_BOOK_EVENTS"}:
        return dict(status="GENUINE_TIMESTAMPED_EVENTS_REQUIRED")
    t=np.asarray(event_times,dtype=float)
    if t.ndim!=1 or len(t)<100 or not np.isfinite(t).all() or (np.diff(t)<=0).any() or t[0]<0:
        return dict(status="INSUFFICIENT_ORDERED_EVENT_HISTORY")
    end=float(end_time if end_time is not None else t[-1])
    if not np.isfinite(end) or end<t[-1] or end<=0:
        raise ValueError("Ventana Hawkes inválida.")
    # alpha = branching*beta; bounding branching below one enforces stationarity.
    def negative_log_likelihood(theta):
        mu,branching,beta=np.exp(theta[0]),.98/(1+np.exp(-theta[1])),np.exp(theta[2])
        memory=0.;terms=[]
        for i,value in enumerate(t):
            if i:
                memory=np.exp(-beta*(value-t[i-1]))*(1+memory)
            terms.append(np.log(mu+branching*beta*memory))
        integral=mu*end+branching*np.sum(-np.expm1(-beta*(end-t)))
        return float(integral-sum(terms))
    rate=len(t)/end
    initial=np.array([np.log(max(1e-8,rate*.7)),-1.,np.log(max(1e-8,rate))])
    solution=minimize(negative_log_likelihood,initial,method="L-BFGS-B",bounds=[(-20,20),(-10,10),(-20,20)],
        options={"maxiter":100})
    if not solution.success:
        return dict(status="NO_HAWKES_FIT")
    mu=np.exp(solution.x[0]);branching=.98/(1+np.exp(-solution.x[1]));beta=np.exp(solution.x[2])
    intensity=mu+branching*beta*np.exp(-beta*(end-t)).sum()
    poisson_ll=len(t)*np.log(rate)-rate*end
    return dict(status="RESEARCH_ONLY",background_rate=float(mu),branching_ratio=float(branching),decay=float(beta),
        current_intensity=float(intensity),negative_log_likelihood=float(solution.fun),
        aic=6+2*float(solution.fun),poisson_aic=2-2*float(poisson_ll),events=len(t),
        interpretation="Intensidad condicional exponencial; los cambios de tasa externos pueden aparentar autoexcitación. No predice flash crashes.")
