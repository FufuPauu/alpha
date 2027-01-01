"""Bounded, dated statistical-arbitrage research. No order authorization."""
from itertools import combinations
import warnings

import numpy as np
from scipy.cluster.vq import kmeans2

from .validation import benjamini_hochberg


def ornstein_uhlenbeck(spread, *, step=1.):
    x=np.asarray(spread,dtype=float)
    if x.ndim!=1 or len(x)<60 or not np.isfinite(x).all() or step<=0:
        return dict(status="INSUFFICIENT_SPREAD_HISTORY")
    design=np.c_[np.ones(len(x)-1),x[:-1]]
    intercept,phi=np.linalg.lstsq(design,x[1:],rcond=None)[0]
    if not 0<phi<1 or np.std(x)<=1e-12:
        return dict(status="NO_STABLE_MEAN_REVERSION",ar1_phi=float(phi))
    theta=-np.log(phi)/step
    mean=intercept/(1-phi)
    error=x[1:]-design@np.array([intercept,phi])
    sigma=float(np.std(error,ddof=2)*np.sqrt(2*theta/(1-phi**2)))
    stationary=sigma/np.sqrt(2*theta)
    return dict(status="FITTED",theta=float(theta),mean=float(mean),sigma=sigma,ar1_phi=float(phi),
        half_life_intervals=float(np.log(2)/theta),stationary_std=float(stationary),
        current_z=float((x[-1]-mean)/stationary) if stationary>0 else None,
        residual_std=float(np.std(error,ddof=2)),observations=len(x),
        interpretation="MLE condicional AR(1)/OU sobre intervalos iguales; no garantiza reversión ni rentabilidad")


def rmt_covariance(returns):
    x=np.asarray(returns,dtype=float)
    if x.ndim!=2 or len(x)<80 or x.shape[1]<1 or not np.isfinite(x).all():
        raise ValueError("Matriz de retornos insuficiente.")
    centered=x-x.mean(axis=0)
    deviations=np.std(centered,axis=0,ddof=1)
    active=deviations>1e-12
    covariance=np.zeros((x.shape[1],x.shape[1]))
    full_correlation=np.full(covariance.shape, np.nan)
    if not active.any():
        return dict(status="CONSTANT_SERIES",covariance=covariance.tolist(),correlation=[[None]*x.shape[1] for _ in active],
                    active_columns=[],noise_modes=0,signal_modes=0)
    z=centered[:,active]/deviations[active]
    correlation=np.atleast_2d(z.T@z/(len(x)-1))
    eigenvalues,eigenvectors=np.linalg.eigh(correlation)
    ratio=z.shape[1]/(len(z)-1)
    upper=(1+np.sqrt(ratio))**2
    noise=eigenvalues<=upper
    cleaned=eigenvalues.copy()
    if noise.any():
        cleaned[noise]=max(0,float(eigenvalues[noise].mean()))
    matrix=(eigenvectors*np.maximum(cleaned,0))@eigenvectors.T
    diagonal=np.sqrt(np.maximum(1e-12,np.diag(matrix)))
    matrix=matrix/np.outer(diagonal,diagonal)
    block=matrix*np.outer(deviations[active],deviations[active])
    covariance[np.ix_(active,active)]=block
    full_correlation[np.ix_(active,active)]=matrix
    return dict(status="AVAILABLE",covariance=covariance.tolist(),
        correlation=np.where(np.isfinite(full_correlation), full_correlation, None).tolist(),
        active_columns=np.flatnonzero(active).tolist(),
        marchenko_pastur_upper=float(upper),aspect_ratio=float(ratio),noise_modes=int(noise.sum()),
        signal_modes=int((~noise).sum()),eigenvalues=eigenvalues.tolist(),
        interpretation="Limpieza MP por promedio de autovalores bajo hipótesis de ruido iid; colas y dependencia temporal pueden violarla")


def svd_residuals(returns, *, components=1):
    x=np.asarray(returns,dtype=float)
    if x.ndim!=2 or len(x)<80 or not np.isfinite(x).all():
        raise ValueError("Se necesita una matriz finita de retornos.")
    center=x.mean(axis=0)
    u,s,vt=np.linalg.svd(x-center,full_matrices=False)
    k=max(0,min(int(components),max(0,min(x.shape)-1)))
    common=(u[:,:k]*s[:k])@vt[:k]
    residual=x-center-common
    variance=float((s*s).sum())
    return dict(status="AVAILABLE",components=k,residuals=residual.tolist(),loadings=vt[:k].tolist(),
        explained_variance=float((s[:k]**2).sum()/variance) if variance else 0,
        interpretation="Factores estadísticos ajustados hasta la fecha de corte; sin identidad económica ni neutralidad futura garantizada")


def spectral_features(values):
    x=np.asarray(values,dtype=float)
    if x.ndim!=1 or len(x)<128 or not np.isfinite(x).all():
        return dict(status="INSUFFICIENT_ORDERED_HISTORY")
    x=x[-256:]
    t=np.arange(len(x))
    detrended=x-np.polyval(np.polyfit(t,x,1),t)
    power=np.abs(np.fft.rfft(detrended*np.hanning(len(x))))**2
    power[0]=0
    total=float(power.sum())
    dominant=int(np.argmax(power)) if total else 0
    # Orthonormal causal-window Haar decomposition; no forward padding.
    haar_length=2**int(np.floor(np.log2(len(detrended))))
    level=detrended[-haar_length:].copy()
    energy=[]
    while len(level)>=4:
        detail=(level[::2]-level[1::2])/np.sqrt(2)
        energy.append(float(detail@detail))
        level=(level[::2]+level[1::2])/np.sqrt(2)
    energy.append(float(level@level))
    mass=sum(energy)
    return dict(status="AVAILABLE",observations=len(x),dominant_period_intervals=float(len(x)/dominant) if dominant else None,
        dominant_power_fraction=float(power[dominant]/total) if total else 0,
        haar_observations=haar_length,haar_energy_fractions=[e/mass if mass else 0 for e in energy],
        interpretation="Características FFT y Haar del prefijo observado; un pico espectral no demuestra un ciclo negociable")


def scan_cointegration(prices, *, max_assets=48,max_pairs=120):
    """Cluster first; test train/held-out spreads with frozen hedge ratios and FDR."""
    try:
        from statsmodels.tsa.stattools import coint,adfuller
        from statsmodels.tsa.vector_ar.vecm import coint_johansen
    except ImportError:
        return dict(status="STATSMODELS_REQUIRED",pairs=[])
    chosen=sorted(prices,key=lambda s:(-len(prices[s]),s))[:max_assets]
    if len(chosen)<2:
        return dict(status="INSUFFICIENT_COMMON_HISTORY",pairs=[])
    common=sorted(set.intersection(*(set(prices[s]) for s in chosen)))
    if len(common)<240:
        return dict(status="INSUFFICIENT_COMMON_HISTORY",pairs=[],observations=len(common))
    values=np.array([[prices[s][d] for s in chosen] for d in common],dtype=float)
    if not np.isfinite(values).all() or (values<=0).any():
        raise ValueError("Precios de pares inválidos.")
    logs=np.log(values)
    boundary=max(160,int(.7*len(logs)))
    training=logs[:boundary]
    returns=np.diff(training,axis=0)
    # Clustering sees only the training prefix. No full-history similarity screen.
    market=returns.mean(axis=1)
    descriptors=np.c_[returns.mean(axis=0),returns.std(axis=0),
        np.array([np.corrcoef(returns[:,i],market)[0,1] if returns[:,i].std()>1e-12 and market.std()>1e-12
                  else 0 for i in range(len(chosen))])]
    scale=np.maximum(np.std(descriptors,axis=0),1e-8)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        _,labels=kmeans2(descriptors/scale,min(max(1,len(chosen)//6),8),minit="++",seed=19)
    pair_indices=sorted(combinations(range(len(chosen)),2),key=lambda p:(labels[p[0]]!=labels[p[1]],chosen[p[0]],chosen[p[1]]))[:max_pairs]
    tested=[]
    for left,right in pair_indices:
        a,b=training[:,left],training[:,right]
        design=np.c_[np.ones(len(b)),b]
        intercept,hedge=np.linalg.lstsq(design,a,rcond=None)[0]
        if np.std(a-design@np.array([intercept,hedge]))<1e-8:
            continue  # Duplicate listings must not become riskless apparent alpha.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                _,pvalue,_=coint(a,b,maxlag=4,autolag="aic")
                level_p=[float(adfuller(v,maxlag=4,autolag="aic")[1]) for v in (a,b)]
                full_spread=logs[:,left]-intercept-hedge*logs[:,right]
                holdout=full_spread[boundary:]
                holdout_p=float(adfuller(holdout,maxlag=min(4,len(holdout)//10),autolag="aic")[1])
                ou=ornstein_uhlenbeck(full_spread[:boundary])
                johansen=coint_johansen(np.c_[a,b],det_order=0,k_ar_diff=1)
                rank=int(sum(johansen.lr1>johansen.cvt[:,1]))
            except (ValueError,np.linalg.LinAlgError):
                continue
        if not np.isfinite([pvalue,holdout_p,*level_p]).all():
            continue
        spread_sd=ou.get("stationary_std")
        z=(float(full_spread[-1])-ou.get("mean",0))/spread_sd if spread_sd else None
        tested.append(dict(left=chosen[left],right=chosen[right],cointegration_p=float(pvalue),
            levels_adf_p=level_p,holdout_adf_p=holdout_p,johansen_rank95=rank,hedge_ratio=float(hedge),
            intercept=float(intercept),ou=ou,current_z=z,train_end=str(common[boundary-1]),
            holdout_start=str(common[boundary]),state="RESEARCH_ONLY"))
    qvalues=benjamini_hochberg([p["cointegration_p"] for p in tested])
    for pair,qvalue in zip(tested,qvalues):
        pair["qvalue"]=qvalue
        half=pair["ou"].get("half_life_intervals",float("inf"))
        pair["statistically_supported"]=bool(qvalue<.05 and pair["holdout_adf_p"]<.05
            and all(p>.05 for p in pair["levels_adf_p"]) and pair["johansen_rank95"]==1 and 1<=half<=63)
        pair["entry_candidate"]=bool(pair["statistically_supported"] and pair["current_z"] is not None and abs(pair["current_z"])>=2)
        pair["execution_blocker"]="PAIRED_SHORT_BORROW_AND_JOINT_EXECUTION_NOT_IN_LONG_ONLY_MANDATE"
    return dict(version="clustered-cointegration-ou-1",status="RESEARCH_ONLY",observations=len(common),assets=chosen,
        pairs_tested=len(tested),pairs=sorted(tested,key=lambda p:(not p["statistically_supported"],p["qvalue"])),
        limitations=["Selección de activos por disponibilidad actual; universo histórico pendiente de verificar.",
            "ADF de niveles y spread, Johansen y FDR son diagnósticos bajo supuestos; no prueban alpha ni estabilidad futura.",
            "Los pares largos/cortos no pueden generar órdenes en el libro solo largo existente."])
