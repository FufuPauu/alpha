"""Purged combinatorial diagnostics and a separate, untouched chronological test."""
from itertools import combinations

import numpy as np

from .validation import selection_statistics


def outer_test_gate(model_mse,baseline_mse,blocks, *, trials):
    statistic=selection_statistics(blocks,trials=trials)
    reasons=[]
    if not np.isfinite([model_mse,baseline_mse]).all() or baseline_mse<=0 or model_mse>=.95*baseline_mse:
        reasons.append("META_TEST_LOSS_NOT_BETTER_THAN_REFERENCE")
    if len(blocks)<12:reasons.append("INSUFFICIENT_NONOVERLAPPING_TEST_BLOCKS")
    if (statistic.get("deflated_sharpe_probability") or 0)<.95:
        reasons.append("DEFLATED_SHARPE_GATE_NOT_PASSED")
    return dict(passed=not reasons,reasons=reasons,selection_statistics=statistic)


def cpcv_splits(indices, *, horizon=21,groups=6,test_groups=2,embargo=5):
    indices=np.asarray(indices,dtype=int)
    if indices.ndim!=1 or len(indices)<groups*8 or not 2<=groups<=8 or not 1<=test_groups<groups:
        return []
    blocks=np.array_split(indices,groups)
    splits=[]
    for selected in combinations(range(groups),test_groups):
        test=np.concatenate([blocks[i] for i in selected])
        train=indices[~np.isin(indices,test)]
        # A label spans [entry, entry+horizon]. Purge every intersecting label
        # and embargo the period after each held-out block's completed labels.
        for i in selected:
            left,right=int(blocks[i][0]),int(blocks[i][-1])+horizon
            train=train[(train+horizon<left)|(train>right+embargo)]
        if len(train)>=16 and len(test)>=8:
            splits.append((train,test))
    return splits


def orthogonalize(signal,bases,train_indices):
    x=np.asarray(signal,dtype=float)
    if any(np.asarray(b).shape!=x.shape for b in bases):
        raise ValueError("Bases de ortogonalización incompatibles.")
    design=np.stack([np.ones_like(x),*bases],axis=-1)
    train=design[train_indices].reshape(-1,design.shape[-1])
    y=x[train_indices].reshape(-1)
    mask=np.isfinite(y)&np.isfinite(train).all(axis=1)
    if mask.sum()<max(30,3*design.shape[-1]):
        return None
    scales=np.maximum(np.std(train[mask],axis=0),1e-8);scales[0]=1
    scaled=train[mask]/scales
    coefficients=np.linalg.solve(scaled.T@scaled+1e-5*np.eye(scaled.shape[1]),scaled.T@y[mask])/scales
    residual=x-np.einsum("tnk,k->tn",design,coefficients)
    deviation=float(np.nanstd(residual[train_indices]))
    if not np.isfinite(deviation) or deviation<1e-8:
        return None
    return dict(signal=residual,coefficients=coefficients.tolist(),training_sd=deviation)


def maximum_correlation(signal,bases,indices):
    largest=0.
    for basis in bases:
        a,b=signal[indices].reshape(-1),basis[indices].reshape(-1)
        valid=np.isfinite(a)&np.isfinite(b)
        if valid.sum()<30:continue
        if np.std(a[valid])<1e-10 or np.std(b[valid])<1e-10:continue
        largest=max(largest,abs(float(np.corrcoef(a[valid],b[valid])[0,1])))
    return largest


def cpcv_formula_diagnostic(signal,target,bases,indices, *, horizon=21,roundtrip_cost=.004,trials=1,prior_signals=()):
    forecasts={};audit=[]
    for train,test in cpcv_splits(indices,horizon=horizon):
        fold_bases = list(bases)
        for prior in prior_signals:
            orthogonal = orthogonalize(prior, fold_bases, train)
            if orthogonal is None:
                break
            fold_bases.append(orthogonal["signal"])
        if len(fold_bases) != len(bases) + len(prior_signals):
            continue
        transformed=orthogonalize(signal,fold_bases,train)
        if transformed is None:continue
        x=transformed["signal"]
        valid=np.isfinite(x[train])&np.isfinite(target[train])
        tx=x[train][valid];ty=target[train][valid]
        if len(tx)<30:continue
        beta=float(tx@ty/(tx@tx+1e-6))
        for t in test:
            predicted=x[t]*beta
            if np.isfinite(predicted).all() and np.isfinite(target[t]).all():
                forecasts.setdefault(int(t),[]).append(predicted)
        audit.append(dict(train_indices=train.tolist(),test_indices=test.tolist()))
    # The same date appears in several CPCV combinations. Average its OOF
    # predictions once, then sample non-overlapping labels for the statistic.
    blocks=[];gains=[];last=-horizon-1
    for t, entries in sorted(forecasts.items()):
        predicted=np.mean(entries,axis=0)
        gains.append(float(np.mean(target[t]**2-(target[t]-predicted)**2)))
        if t<=last+horizon:continue
        positive=np.maximum(0,predicted)
        weights=positive/max(1e-12,positive.sum()) if positive.sum()>0 else np.zeros(len(positive))
        blocks.append(float(weights@target[t]-roundtrip_cost*weights.sum()))
        last=t
    return dict(status="CPCV_DIAGNOSTIC" if audit else "INSUFFICIENT_PURGED_FOLDS",folds=len(audit),audit=audit,
        mean_oof_loss_improvement=float(np.mean(gains)) if gains else None,nonoverlapping_blocks=blocks,
        selection_statistics=selection_statistics(blocks,trials=trials),
        interpretation="CPCV en desarrollo condicionado a las fórmulas preseleccionadas. Las transformaciones y los coeficientes se reajustan por fold.")


def fit_convex_meta(signals,target,train_indices, *, costs=None):
    if not signals:return dict(status="NO_SURVIVING_SIGNALS")
    design=np.stack(signals,axis=-1)
    train=design[train_indices].reshape(-1,len(signals));y=target[train_indices].reshape(-1)
    valid=np.isfinite(train).all(axis=1)&np.isfinite(y)
    if valid.sum()<50:return dict(status="INSUFFICIENT_META_TRAINING")
    center=np.mean(train[valid],axis=0);scale=np.maximum(1e-8,np.std(train[valid],axis=0))
    x=np.clip((train[valid]-center)/scale,-5,5)
    drag=np.asarray(costs if costs is not None else [.004]*len(signals))
    weights_fit = None
    try:
        import cvxpy as cp
    except ImportError:
        pass
    else:
        weights=cp.Variable(len(signals),nonneg=True)
        problem=cp.Problem(cp.Minimize(cp.sum_squares(x@weights-y[valid])/len(x)+.01*cp.sum_squares(weights)+drag@weights),
                           [cp.sum(weights)<=1,weights<=.5])
        solvers=cp.installed_solvers()
        for solver, options in (("CLARABEL", {"max_iter": 150}), ("OSQP", {"max_iter": 2000})):
            if solver not in solvers:
                continue
            try:
                problem.solve(solver=solver, **options)
            except cp.error.SolverError:
                continue
            if problem.status == cp.OPTIMAL and weights.value is not None:
                candidate = np.asarray(weights.value)
                if np.isfinite(candidate).all() and candidate.min() >= -1e-6 and candidate.max() <= .5+1e-6 and candidate.sum() <= 1+1e-6:
                    weights_fit = np.clip(candidate, 0, .5)
                    weights_fit /= max(1., weights_fit.sum())
                    method = f"CVXPY_{solver}"
                    break
    if weights_fit is None:
        from scipy.optimize import minimize
        solution=minimize(lambda w:float(np.mean((x@w-y[valid])**2)+.01*(w@w)+drag@w),
            np.zeros(len(signals)),jac=lambda w:2*x.T@(x@w-y[valid])/len(x)+.02*w+drag,
            bounds=[(0,.5)]*len(signals),constraints={"type":"ineq","fun":lambda w:1-w.sum()},method="SLSQP")
        if not solution.success:return dict(status="NO_CONVEX_META_SOLUTION")
        weights_fit=solution.x;method="SCIPY_CONVEX_QUADRATIC"
    normalized=np.clip((design-center)/scale,-5,5)
    predicted=normalized@weights_fit
    return dict(status="FITTED_RESEARCH_META",weights=weights_fit.tolist(),center=center.tolist(),scale=scale.tolist(),
        prediction=predicted,method=method,return_basis="GROSS_ACTIVE_RETURN_BEFORE_EXECUTION_COSTS",
        interpretation="Ensamblaje convexo regularizado y penalizado por fricción; el vector es experimental hasta validación completa")
