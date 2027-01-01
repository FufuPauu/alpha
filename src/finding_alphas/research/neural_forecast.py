"""Small trainable residual MLP ensembles; JSON weights, bounded CPU, no live RL.

Training labels and temporal partitions are owned by forecasts.py. All layers
are trained by backpropagation. Inference needs NumPy only and never retrains.
"""
import numpy as np
from scipy.optimize import minimize


VERSION = "mcmc-graph-residual-mlp-2"
MIN_OBSERVATIONS = 180
HIDDEN = 8
SEEDS = (37, 71, 109)


def _unpack(theta, width):
    end = width*HIDDEN
    return theta[:end].reshape(width,HIDDEN),theta[end:end+HIDDEN],theta[end+HIDDEN:-1],theta[-1]


def _loss(theta, x, target, weights):
    a,b,c,d = _unpack(theta,x.shape[1])
    hidden = np.tanh(x@a+b)
    error = hidden@c+d-target
    total = weights.sum()
    # Huber limits extreme-label influence; weight decay discourages nonlinear
    # corrections unless they improve on the regularised linear anchor.
    derivative = weights*np.clip(error,-.1,.1)/total
    back = derivative[:,None]*c*(1-hidden*hidden)
    penalty = .002
    loss = np.sum(weights*np.where(abs(error)<=.1,.5*error**2,.1*(abs(error)-.05)))/total
    gradient = np.r_[(x.T@back).ravel(),back.sum(axis=0),hidden.T@derivative,derivative.sum()]
    regularized = theta.copy();regularized[-1] = 0
    return float(loss+.5*penalty*(regularized@regularized)),gradient+penalty*regularized


def fit_residuals(x, target, weights, groups):
    x = np.asarray(x, dtype=float)
    target = np.asarray(target, dtype=float)
    weights = np.asarray(weights, dtype=float)
    groups = np.asarray(groups)
    if (x.ndim != 2 or x.shape[1] == 0 or target.shape != (len(x),)
            or weights.shape != target.shape or groups.shape != target.shape
            or not np.isfinite(x).all() or not np.isfinite(target).all()
            or not np.isfinite(weights).all() or np.any(weights <= 0)):
        raise ValueError("Entradas incompatibles o no finitas para la red residual.")
    if len(x)<MIN_OBSERVATIONS:
        raise ValueError("La red necesita al menos 180 resultados maduros de entrenamiento.")
    # Group resampling respects contemporaneous dependence between issuers.
    if len(x)>4096:
        selected=np.linspace(0,len(x)-1,4096,dtype=int)
        x,target,weights,groups=x[selected],target[selected],weights[selected],groups[selected]
    unique = np.unique(groups)
    if len(unique)<12:
        raise ValueError("La red necesita al menos doce meses de entrenamiento.")
    from finding_alphas.adapters.mcmcneuro import training_graph
    graph=training_graph(x,groups)
    # Retain raw features alongside graph messages; smoothing cannot erase a
    # disconfirming financial signal. The graph is frozen during inference.
    x=np.c_[x,x@np.asarray(graph["projection"]).T]
    networks=[]
    for seed in SEEDS:
        rng=np.random.default_rng(seed)
        multiplicity={g:0 for g in unique}
        for g in rng.choice(unique,len(unique),replace=True):multiplicity[g]+=1
        sampled=weights*np.array([multiplicity[g] for g in groups])
        theta=np.r_[rng.normal(0,.08,(x.shape[1],HIDDEN)).ravel(),np.zeros(HIDDEN),
                    rng.normal(0,.01,HIDDEN),0.]
        solution=minimize(_loss,theta,args=(x,np.asarray(target),sampled),jac=True,
                          method="L-BFGS-B",options={"maxiter":100,"ftol":1e-10,"maxls":20})
        if not np.isfinite(solution.x).all() or not np.isfinite(solution.fun):
            raise ValueError("Entrenamiento neuronal no finito.")
        a,b,c,d=_unpack(solution.x,x.shape[1])
        networks.append(dict(input_weights=a.tolist(),hidden_bias=b.tolist(),output_weights=c.tolist(),
                             output_bias=float(d),iterations=int(solution.nit),converged=bool(solution.success)))
    return dict(version=VERSION,networks=networks,hidden_units=HIDDEN,training_months=len(unique),graph=graph,
                training_rows_used=len(x),max_training_rows=4096,
                training_rule="SUPERVISED_MATURE_OUTCOME_BACKPROPAGATION",
                uncertainty_basis="Dispersión de tres redes con remuestreo mensual; no cobertura probabilística certificada")


def predict_residuals(model,x):
    projection = np.asarray(model["graph"]["projection"])
    # Archived v1 models learned with the original matrix orientation.
    if model.get("version") == VERSION:
        projection = projection.T
    x=np.c_[x,x@projection]
    predictions=np.column_stack([np.tanh(x@np.asarray(n["input_weights"])+n["hidden_bias"])@
        np.asarray(n["output_weights"])+n["output_bias"] for n in model["networks"]])
    return predictions.mean(axis=1),predictions.std(axis=1,ddof=1)
