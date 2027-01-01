"""Challenger mathematics. Outputs are diagnostic and never an execution input."""
import numpy as np

from .security import snapshot_security
from .valuation import adjacent, simulation_summary, _planned_reinvestment


SHADOW_VERSION = "shadow-research-1"


def fading_value(revenue, growth, margin, tax, investment, rate, terminal_growth,
                 terminal_margin, opening_roic, years, net_claims, shares, plan=None):
    """Vectorized FCFF with an explicit fade of incremental ROIC towards WACC."""
    revenue = np.asarray(revenue, dtype=float)
    pv = np.zeros(np.broadcast(revenue,growth,margin,rate,terminal_growth).shape)
    for year in range(1,years+1):
        fade = (year-1)/(years-1)
        g = growth+(terminal_growth-growth)*fade
        m = margin+(terminal_margin-margin)*fade
        roic = opening_roic+(rate-opening_roic)*fade
        if plan:
            step = plan[year-1]
            g = g+step["growth_adjustment"]
            m = m+step["margin_adjustment"]
            reinvestment = _planned_reinvestment(step,g,m,tax,roic)
        else:
            reinvestment = np.maximum(investment,np.maximum(g,0)*np.maximum(m*(1-tax),0)/roic)
        revenue = revenue*(1+g)
        pv += revenue*(m*(1-tax)-reinvestment)/(1+rate)**year
    reinvestment = np.maximum(0 if plan else investment,np.maximum(terminal_growth,0)*np.maximum(terminal_margin*(1-tax),0)/rate)
    terminal = revenue*(1+terminal_growth)*(terminal_margin*(1-tax)-reinvestment)/(rate-terminal_growth)/(1+rate)**years
    return (pv+terminal-net_claims)/shares


def shadow_research(snapshot):
    result = dict(version=SHADOW_VERSION, mode="SHADOW_ONLY", executable=False,
                  economic_validation="UNVALIDATED_OUT_OF_SAMPLE")
    v = snapshot.get("valuation") or {}
    if v.get("method") != "FCFF" or v.get("status") != "COMPLETE" or not snapshot_security(snapshot)["common_equity_model_allowed"]:
        return result | dict(status="NOT_APPLICABLE", reason="Requiere una acción compatible con FCFF completo.")
    a = v.get("assumptions") or {}
    keys = ("growth","operating_margin","tax_rate","net_reinvestment_ratio","discount_rate",
            "terminal_growth","terminal_margin","terminal_roic","years","net_debt","shares","comparison_price")
    if any(a.get(k) is None or not np.isfinite(a[k]) for k in keys) or not snapshot.get("annual"):
        return result | dict(status="INSUFFICIENT_INPUTS")
    base = dict(revenue=snapshot["annual"][0]["values"]["revenue"],growth=a["growth"],
                margin=a["operating_margin"],tax=a["tax_rate"],investment=a["net_reinvestment_ratio"],
                rate=a["discount_rate"],terminal_growth=a["terminal_growth"],terminal_margin=a["terminal_margin"],
                opening_roic=a["terminal_roic"],years=a["years"],plan=a.get("forecast_plan"),
                net_claims=a["net_debt"]+a.get("non_common_claims",0),shares=a["shares"])
    if min(base["opening_roic"],base["shares"],base["rate"])<=0 or base["rate"]-base["terminal_growth"]<.01-1e-12:
        return result | dict(status="INSUFFICIENT_INPUTS")
    fade_price = float(fading_value(**base))
    stressed = base | dict(growth=base["growth"]-.05,margin=base["margin"]-.05,
                          terminal_margin=base["terminal_margin"]-.05,
                          rate=base["rate"]+.02,terminal_growth=min(0,base["terminal_growth"]))
    result |= dict(status="AVAILABLE",production_price=v["price"],roic_fade_price=fade_price,
                   roic_fade_upside=fade_price/a["comparison_price"]-1,
                   joint_stress_price=float(fading_value(**stressed)),
                   terminal_roic=base["rate"],
                   stress_assumptions=dict(growth_change=-.05,margin_change=-.05,discount_change=.02,
                                           terminal_growth=stressed["terminal_growth"]),
                   interpretation="Escenarios de convergencia y estrés; no valor verificado ni probabilidad de beneficio")
    changes = []
    for current,old in zip(snapshot["annual"],snapshot["annual"][1:]):
        x,y = current["values"],old["values"]
        if (adjacent(current["period_end"],old["period_end"]) and x.get("revenue",0)>0
                and y.get("revenue",0)>0 and x.get("ebit") is not None and y.get("ebit") is not None):
            changes.append((x["revenue"]/y["revenue"]-1,x["ebit"]/x["revenue"]-y["ebit"]/y["revenue"]))
    result["historical_change_observations"] = len(changes)
    if len(changes)<6:
        return result | dict(uncertainty_status="INSUFFICIENT_HISTORY",uncertainty=None)
    # Shrink noisy company estimates towards explicitly disclosed stress priors.
    observations = np.asarray(changes)
    covariance = np.cov(observations,rowvar=False,ddof=1)
    prior = np.array([[.035**2,.5*.035*.025],[.5*.035*.025,.025**2]])
    weight = (len(changes)-1)/(len(changes)-1+6)
    covariance = weight*covariance+(1-weight)*prior
    rng = np.random.default_rng(a.get("seed",42))
    normal = rng.multivariate_normal([0,0],covariance,10_000)
    # Unit-variance Student t6 is a stress distribution, not a fitted probability law.
    shocks = normal/np.sqrt(rng.chisquare(6,10_000)[:,None]/4)
    rates = base["rate"]+rng.standard_normal(10_000)*.014
    tg = base["terminal_growth"]+rng.standard_normal(10_000)*.007
    g,m = base["growth"]+shocks[:,0],base["margin"]+shocks[:,1]
    valid = (rates>=.02)&(rates<=.50)&(tg>=-.05)&(tg<=.06)&(rates>=tg+.01)&(g>-.8)&(m>=-.5)&(m<=1)
    end_margin = base["terminal_margin"]+.5*shocks[valid,1]
    draws = base | dict(growth=g[valid],margin=m[valid],rate=rates[valid],terminal_growth=tg[valid],terminal_margin=end_margin)
    simulated = fading_value(**draws)
    return result | dict(uncertainty_status="CONDITIONAL_STRESS_DISTRIBUTION",
        uncertainty=simulation_summary(simulated,a["comparison_price"],10_000,
            definition="ROIC converge a WACC; shocks de crecimiento/margen con covarianza histórica regularizada y colas t6; supuestos no calibrados a resultados futuros"),
        growth_margin_covariance=covariance.tolist(),empirical_weight=weight,
        distribution_assumptions=dict(student_degrees_of_freedom=6,discount_sd=.014,terminal_growth_sd=.007))
