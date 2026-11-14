"""Out-of-sample skill against naive references with overlapping-label blocks."""
import numpy as np


def predictive_quality(actual,predicted,historical_mean,*,block_length=1,seed=42,trials=1,bootstrap_samples=1024):
    y,p,b = (np.asarray(v,dtype=np.float64) for v in (actual,predicted,historical_mean))
    if y.ndim!=1 or len(y)<3 or y.shape!=p.shape or y.shape!=b.shape or not np.isfinite([y,p,b]).all():
        raise ValueError("Three aligned finite out-of-sample vectors required")
    n = len(y)
    if not isinstance(block_length,(int,np.integer)) or isinstance(block_length,bool) or block_length<1:
        raise ValueError("Positive integer block length required")
    if not isinstance(trials,(int,np.integer)) or isinstance(trials,bool) or trials<1:
        raise ValueError("Positive declared research trial count required")
    if not isinstance(bootstrap_samples,(int,np.integer)) or not 512<=bootstrap_samples<=65536:
        raise ValueError("Bootstrap samples must be an integer in 512..65536")
    block = min(int(block_length),n)
    errors = abs(y-p)
    baseline_errors = {"historical_mean":abs(y-b),"zero_return":abs(y)}
    best = min(baseline_errors,key=lambda k:baseline_errors[k].mean())
    difference = baseline_errors[best]-errors
    rng = np.random.default_rng(seed)
    estimates = []
    # Bound temporary index storage for long series; never materialize B*n at once.
    batch=max(1,min(64,1_000_000//n))
    for begin in range(0,bootstrap_samples,batch):
        starts=rng.integers(0,n,size=(min(batch,bootstrap_samples-begin),int(np.ceil(n/block))))
        indices=((starts[:,:,None]+np.arange(block))%n).reshape(len(starts),-1)[:,:n]
        estimates.extend(np.mean(difference[indices],axis=1).tolist())
    estimates=np.asarray(estimates,dtype=np.float64)
    low,high = np.quantile(estimates,[.025,.975])
    adjusted_low,adjusted_high=np.quantile(estimates,[.025/trials,1-.025/trials])
    observed=float(difference.mean())
    # Recenter the bootstrap distribution under the null of zero improvement.
    p_value=float((1+np.count_nonzero(estimates-observed>=observed))/(bootstrap_samples+1))
    adjusted_p=min(1.,trials*p_value)
    enough = n>=60 and n//block>=10
    resolution=trials/(bootstrap_samples+1)<=.05
    status = ("OOS_CANDIDATE" if enough and resolution and adjusted_low>0 and adjusted_p<=.05
              else "MULTIPLE_TESTING_RESOLUTION_INSUFFICIENT" if enough and not resolution
              else "NO_SKILL_DEMONSTRATED" if enough else "INSUFFICIENT_INDEPENDENT_BLOCKS")
    return dict(status=status,observations=n,block_length=block,effective_blocks=n//block,
                model_mae=float(errors.mean()),baseline_mae={k:float(v.mean()) for k,v in baseline_errors.items()},
                benchmark=best,mae_improvement=observed,mae_improvement_ci95=[float(low),float(high)],
                declared_trials=int(trials),bootstrap_samples=int(bootstrap_samples),bootstrap_p_value=p_value,
                adjusted_p_value=adjusted_p,multiple_testing_method="Bonferroni on caller-declared trials; not a DSR or an audited research registry",
                mae_improvement_familywise_ci=[float(adjusted_low),float(adjusted_high)],
                validation_scope="Caller-supplied chronological OOS vectors; this function does not verify PIT vintages, purging, universe selection, execution costs or the total number of experiments",
                directional_accuracy=float(np.mean(np.sign(p)==np.sign(y))),
                qualification="Bootstrap circular por bloques y prueba unilateral de mejora media bajo nulo centrado; ajuste por intentos declarados. Candidato interno, no validación externa ni probabilidad de acertar.")
