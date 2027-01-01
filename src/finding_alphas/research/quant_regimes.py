"""Gaussian HMM with Baum-Welch training and causal held-out filtering."""
import numpy as np
from scipy.special import logsumexp


def _emissions(x,mean,variance):
    return -.5*(np.log(2*np.pi*variance)[None,:]+(x[:,None]-mean[None,:])**2/variance[None,:])


def _forward(log_emission,transition,initial):
    log_transition=np.log(np.maximum(transition,1e-15))
    alpha=np.empty_like(log_emission)
    alpha[0]=np.log(np.maximum(initial,1e-15))+log_emission[0]
    for t in range(1,len(alpha)):
        alpha[t]=log_emission[t]+logsumexp(alpha[t-1,:,None]+log_transition,axis=0)
    return alpha,float(logsumexp(alpha[-1]))


def fit_hmm(returns, *, states=3,iterations=50):
    x=np.asarray(returns,dtype=float)
    if x.ndim!=1 or len(x)<126 or not np.isfinite(x).all() or not 2<=states<=4:
        return dict(status="INSUFFICIENT_HMM_HISTORY")
    if np.std(x)<1e-8:
        return dict(status="CONSTANT_HMM_SERIES")
    mean=np.quantile(x,np.linspace(.15,.85,states))
    variance=np.full(states,max(float(np.var(x)),1e-8))
    transition=np.full((states,states),.05/max(1,states-1));np.fill_diagonal(transition,.95)
    initial=np.full(states,1/states)
    previous=-np.inf
    for iteration in range(iterations):
        emission=_emissions(x,mean,variance)
        forward,likelihood=_forward(emission,transition,initial)
        backward=np.zeros_like(forward)
        log_transition=np.log(np.maximum(transition,1e-15))
        for t in range(len(x)-2,-1,-1):
            backward[t]=logsumexp(log_transition+emission[t+1,None,:]+backward[t+1,None,:],axis=1)
        posterior=np.exp(forward+backward-likelihood)
        mass=posterior.sum(axis=0)+1e-10
        transition_mass=np.zeros((states,states))
        for t in range(len(x)-1):
            transition_mass+=np.exp(forward[t,:,None]+log_transition+emission[t+1,None,:]+backward[t+1,None,:]-likelihood)
        # Weak persistent prior avoids single-observation explosive state switches.
        transition_mass+=.1*np.ones((states,states))+np.eye(states)
        transition=transition_mass/transition_mass.sum(axis=1,keepdims=True)
        mean=(posterior*x[:,None]).sum(axis=0)/mass
        variance=np.maximum(1e-8,(posterior*(x[:,None]-mean)**2).sum(axis=0)/mass)
        initial=np.maximum(1e-9,posterior[0]);initial/=initial.sum()
        if iteration>2 and abs(likelihood-previous)<1e-6:
            break
        previous=likelihood
    order=np.argsort(variance)
    return dict(status="FITTED",means=mean[order].tolist(),variances=variance[order].tolist(),
        transition=transition[np.ix_(order,order)].tolist(),initial=initial[order].tolist(),
        log_likelihood=likelihood,iterations=iteration+1,observations=len(x))


def filter_hmm(returns,model, *, initial=None):
    x=np.asarray(returns,dtype=float)
    if model.get("status")!="FITTED" or x.ndim!=1 or not len(x) or not np.isfinite(x).all():
        return dict(status="INVALID_HMM_INPUT")
    mean,variance=np.asarray(model["means"]),np.asarray(model["variances"])
    transition=np.asarray(model["transition"])
    prior=np.asarray(model["initial"] if initial is None else initial,dtype=float)
    path=[]
    for value in x:
        probability=prior@transition
        log_probability=np.log(np.maximum(probability,1e-15))+_emissions(np.array([value]),mean,variance)[0]
        prior=np.exp(log_probability-logsumexp(log_probability))
        path.append(prior.tolist())
    return dict(status="FILTERED",probabilities=path,last=path[-1],
        interpretation="Filtro hacia delante con parámetros ya ajustados; no usa suavizado ni Viterbi sobre observaciones futuras")


def hmm_research(returns):
    x=np.asarray(returns,dtype=float)
    if x.ndim!=1 or len(x)<220 or not np.isfinite(x).all():
        return dict(status="INSUFFICIENT_HMM_HISTORY")
    split=max(126,int(.7*len(x)))
    model=fit_hmm(x[:split])
    if model["status"]!="FITTED":
        return model
    trained_filter=filter_hmm(x[:split],model)
    test=filter_hmm(x[split:],model,initial=trained_filter["last"])
    states=len(model["means"])
    labels=["LOW_VARIANCE",*(f"INTERMEDIATE_{i}" for i in range(1,states-1)),"HIGH_VARIANCE"]
    # Viterbi is confined to a labelled retrospective training diagnostic.
    emission=_emissions(x[:split],np.asarray(model["means"]),np.asarray(model["variances"]))
    log_transition=np.log(np.maximum(model["transition"],1e-15))
    value=np.log(np.maximum(model["initial"],1e-15))+emission[0]
    pointers=[]
    for row in emission[1:]:
        options=value[:,None]+log_transition
        pointers.append(options.argmax(axis=0));value=row+options.max(axis=0)
    state=int(value.argmax());path=[state]
    for pointer in reversed(pointers):
        state=int(pointer[state]);path.append(state)
    return dict(version="gaussian-hmm-causal-1",status="RESEARCH_ONLY",model=model,
        training_observations=split,holdout_observations=len(x)-split,
        current_probabilities=dict(zip(labels,test["last"])),
        training_viterbi_path=list(reversed(path)),live_method="FORWARD_FILTER_ONLY",
        interpretation="Estados estadísticos de retorno/varianza; no etiquetas macroeconómicas ni probabilidades de éxito")
