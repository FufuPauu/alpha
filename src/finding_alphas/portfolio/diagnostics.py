"""Dated portfolio diagnostics, separate from target selection and trade authority."""
import numpy as np

from finding_alphas.research.risk import empirical_tail


def risk_diagnostics(returns,symbols,weights,*,draws=500,block_length=5,seed=42):
    x,w=np.asarray(returns,dtype=float),np.asarray(weights,dtype=float)
    base=dict(version="tail-attribution-1",basis="Libro ejecutado; intervalos históricos comunes en EUR",
              interpretation="Riesgo histórico y estabilidad de la muestra; no probabilidad de pérdidas futuras")
    if (x.ndim!=2 or x.shape[1]!=len(symbols) or w.shape!=(len(symbols),) or len(x)<80
            or not np.isfinite(x).all() or not np.isfinite(w).all() or (w<0).any()):
        return base | dict(status="INSUFFICIENT_COMMON_HISTORY")
    loss=-(x@w)
    var,es=empirical_tail(loss,.95)
    # Exact fractional tail mass; ties receive equal weights, avoiding arbitrary
    # allocation of identical portfolio-loss days to one asset.
    threshold=float(np.quantile(loss,.95,method="inverted_cdf"))
    above=loss>threshold
    equal=loss==threshold
    mass=.05*len(loss)
    tail=above.astype(float)
    tail[equal]=max(0,mass-int(above.sum()))/int(equal.sum())
    contribution=(-(x*w)*tail[:,None]).sum(axis=0)/mass if es>0 else np.zeros(len(w))
    rng=np.random.default_rng(seed)
    length=min(max(1,int(block_length)),len(x))
    starts=rng.integers(0,len(x),size=(draws,int(np.ceil(len(x)/length))))
    indices=((starts[:,:,None]+np.arange(length))%len(x)).reshape(draws,-1)[:,:len(x)]
    samples=loss[indices]
    levels=np.quantile(samples,.95,axis=1,method="inverted_cdf")
    estimates=np.maximum(0,levels+np.maximum(samples-levels[:,None],0).mean(axis=1)/.05)
    low,high=np.quantile(estimates,[.05,.95])
    equity=float(w.sum())
    return base | dict(status="AVAILABLE",observations=len(x),tail_observations=mass,
        var95_daily=var,es95_daily=es,
        contributions=[dict(symbol=s,weight=float(a),es_contribution=float(c)) for s,a,c in zip(symbols,w,contribution)],
        effective_positions=equity**2/float(w@w) if w@w>0 else 0,
        sampling_interval=dict(low=float(low),high=float(high),level=.90,draws=draws,
            block_length=length,seed=seed,method="Bootstrap circular de bloques de intervalos comunes",
            limitation="Intervalo de estabilidad condicionado al histórico; no cubre regímenes ausentes ni riesgo de modelo"))
