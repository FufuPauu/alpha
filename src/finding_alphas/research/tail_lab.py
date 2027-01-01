"""Extreme tails and distributional ambiguity with explicit finite-sample limits."""
import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import logsumexp
from scipy.stats import genpareto


def robust_tail(returns,weights, *, radius=.00025,confidence=.95):
    r=np.asarray(returns,dtype=float);w=np.asarray(weights,dtype=float)
    if r.ndim!=2 or r.shape[1]!=len(w) or len(r)<80 or not np.isfinite(r).all() or not np.isfinite(w).all():
        raise ValueError("Finite aligned tail inputs required")
    if radius<0 or not .9<=confidence<=.995:raise ValueError("Tail domain")
    loss=-r@w
    # Rockafellar-Uryasev empirical CVaR including threshold ties, rather than
    # averaging all tied losses and changing the intended tail probability.
    q=float(np.quantile(loss,confidence))
    es=float(q+np.maximum(loss-q,0).mean()/(1-confidence))
    penalty=float(radius*np.max(np.abs(w),initial=0)/(1-confidence))
    def entropic(log_z):
        z=np.exp(log_z)
        return float((logsumexp(z*loss)-np.log(len(loss))-np.log(1-confidence))/z)
    optimum=minimize_scalar(entropic,bounds=(-5,14),method="bounded")
    threshold=float(np.quantile(loss,.95));excess=loss[loss>threshold]-threshold
    evt=dict(status="INSUFFICIENT_EXTREME_EXCEEDANCES",exceedances=len(excess),required=40)
    if len(excess)>=40 and np.std(excess)>1e-10:
        shape,_,scale=genpareto.fit(excess,floc=0)
        if 0<scale and shape<1:
            tail_probability=len(excess)/len(loss);p=.99
            quantile=threshold+(scale/shape*((tail_probability/(1-p))**shape-1) if abs(shape)>1e-8 else scale*np.log(tail_probability/(1-p)))
            evt=dict(status="POT_GPD_DIAGNOSTIC",shape=float(shape),scale=float(scale),threshold=threshold,
                exceedances=len(excess),var99=float(quantile),es99=float((quantile+scale-shape*threshold)/(1-shape)))
        else:evt=dict(status="UNSTABLE_OR_INFINITE_TAIL_MEAN",shape=float(shape),exceedances=len(excess))
    return dict(status="RESEARCH_TAIL_DIAGNOSTIC",empirical_cvar=es,wasserstein_cvar_upper_bound=es+penalty,
        ambiguity_penalty=penalty,transport_norm="L1_ON_RETURN_VECTORS",radius=radius,
        radius_calibrated=False,entropic_var_upper_bound=float(optimum.fun),extreme_value=evt,
        interpretation="Cota conservadora CVaR para W1 bajo soporte sin restringir. El radio es supuesto, no cobertura estadística calibrada.")
