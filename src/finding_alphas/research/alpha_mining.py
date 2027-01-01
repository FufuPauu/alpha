"""Causal feature terminals and bounded, registered GP/MCTS formula discovery."""
from dataclasses import dataclass,field
from math import log,sqrt

import numpy as np

from .alphas import digest


UNARY=("neg","mean5","mean21","rank21","cross_z")
BINARY=("add","sub","mul","div","corr21")
ARITY={**dict.fromkeys(UNARY,1),**dict.fromkeys(BINARY,2)}


def rolling(values,window,kind):
    x=np.asarray(values,dtype=float)
    result=np.full_like(x,np.nan)
    if len(x)<window:return result
    views=np.lib.stride_tricks.sliding_window_view(x,window,axis=0)
    valid=np.isfinite(views).all(axis=-1)
    safe=np.where(np.isfinite(views),views,0)
    if kind=="mean":out=safe.mean(axis=-1)
    elif kind=="std":out=safe.std(axis=-1,ddof=1)
    elif kind=="rank":out=((safe<safe[:,:,-1,None]).sum(axis=-1)+.5*(safe==safe[:,:,-1,None]).sum(axis=-1))/window
    else:raise ValueError("Operador temporal desconocido.")
    result[window-1:]=np.where(valid,out,np.nan)
    return result


def causal_terminals(prices, *, factor_window=120,refit_every=21):
    p=np.asarray(prices,dtype=float)
    if p.ndim!=2 or len(p)<200 or p.shape[1]<2 or not np.isfinite(p).all() or (p<=0).any():
        raise ValueError("Panel causal insuficiente.")
    returns=np.full_like(p,np.nan);returns[1:]=p[1:]/p[:-1]-1
    bank={"return1":returns,"volatility20":rolling(returns,20,"std"),"return_rank21":rolling(returns,21,"rank")}
    for period in (5,21,63):
        values=np.full_like(p,np.nan);values[period:]=p[period:]/p[:-period]-1
        bank[f"momentum{period}"]=values
    bank["reversal5"]=-bank["momentum5"]
    logp=np.log(p)
    bank["haar_short"]=rolling(logp,2,"mean")-rolling(logp,8,"mean")
    spectrum=np.full_like(p,np.nan)
    for t in range(63,len(p)):
        window=logp[t-63:t+1]
        line=np.linspace(0,1,len(window))[:,None]
        detrended=window-window[0]-line*(window[-1]-window[0])
        power=np.abs(np.fft.rfft(detrended*np.hanning(64)[:,None],axis=0))**2
        spectrum[t]=power[2:9].sum(axis=0)/np.maximum(1e-12,power[1:].sum(axis=0))
    bank["fft_short_power"]=spectrum
    residual=np.full_like(p,np.nan);common=np.full_like(p,np.nan)
    factor_bases=[np.full_like(p,np.nan) for _ in range(min(3,max(1,p.shape[1]-1)))]
    loading=None;mean=None;fit_dates=[]
    for t in range(factor_window+1,len(p)):
        if loading is None or (t-factor_window-1)%refit_every==0:
            observed=returns[t-factor_window:t]
            mean=observed.mean(axis=0)
            _,_,vectors=np.linalg.svd(observed-mean,full_matrices=False)
            loading=vectors[:min(3,max(1,p.shape[1]-1))]
            fit_dates.append(dict(fit_end_index=t-1,first_applied_index=t))
        coefficients=(returns[t]-mean)@loading.T
        for k in range(len(loading)):
            factor_bases[k][t]=coefficients[k]*loading[k]
        common[t]=coefficients@loading
        residual[t]=returns[t]-mean-common[t]
    bank["residual_return"]=residual
    bank["residual_rank21"]=rolling(residual,21,"rank")
    mean_market=np.nansum(returns,axis=1)/np.maximum(1,np.isfinite(returns).sum(axis=1))
    return dict(terminals=bank,factor_basis=common,factor_bases=factor_bases,market_basis=np.repeat(mean_market[:,None],p.shape[1],axis=1),
        factor_fit_audit=fit_dates,
        interpretation="Cada filtro usa su prefijo; SVD se ajusta antes de aplicar el retorno actual. Residuos estadísticos, no alphas puros.")


def nodes(tree):
    return 1 if isinstance(tree,str) else 1+sum(nodes(t) for t in tree[1:])


def evaluate_formula(tree,terminals,cache=None):
    cache={} if cache is None else cache
    identity=digest(tree)
    if identity in cache:return cache[identity]
    if isinstance(tree,str):
        if tree not in terminals:raise ValueError("Terminal no permitido.")
        return terminals[tree]
    if not isinstance(tree,(tuple,list)) or not tree or tree[0] not in ARITY or len(tree)!=1+ARITY[tree[0]] or nodes(tree)>15:
        raise ValueError("Fórmula fuera de la gramática permitida.")
    op=tree[0];args=[evaluate_formula(t,terminals,cache) for t in tree[1:]]
    a=args[0]
    with np.errstate(divide="ignore",invalid="ignore",over="ignore"):
        if op=="neg":value=-a
        elif op.startswith("mean"):value=rolling(a,int(op[4:]),"mean")
        elif op=="rank21":value=rolling(a,21,"rank")
        elif op=="cross_z":
            count=np.isfinite(a).sum(axis=1)
            mean=np.nansum(a,axis=1)/np.maximum(count,1)
            variance=np.nansum((a-mean[:,None])**2,axis=1)/np.maximum(count,1)
            value=(a-mean[:,None])/np.maximum(1e-8,np.sqrt(variance))[:,None]
        elif op=="add":value=a+args[1]
        elif op=="sub":value=a-args[1]
        elif op=="mul":value=a*args[1]
        elif op=="div":value=np.where(np.isfinite(a)&np.isfinite(args[1]),np.divide(a,args[1],out=np.zeros_like(a),where=abs(args[1])>1e-6),np.nan)
        else:
            b=args[1];ma=rolling(a,21,"mean");mb=rolling(b,21,"mean")
            value=(rolling(a*b,21,"mean")-ma*mb)/np.maximum(1e-8,rolling(a,21,"std")*rolling(b,21,"std"))
            value*=21/20
    value=np.where(np.isfinite(value),np.clip(value,-20,20),np.nan)
    cache[identity]=value
    return value


def rank_ic(signal,target,indices):
    values=[]
    for t in indices:
        valid=np.isfinite(signal[t])&np.isfinite(target[t])
        if valid.sum()<5:continue
        x,y=signal[t,valid],target[t,valid]
        if np.std(x)<1e-10 or np.std(y)<1e-10:continue
        # Stable average-tie ranks, rather than arbitrary ordering of constants.
        from scipy.stats import rankdata
        corr=np.corrcoef(rankdata(x),rankdata(y))[0,1]
        if np.isfinite(corr):values.append(float(corr))
    return float(np.mean(values)) if values else None


def discover_formulas(terminals,target,train_indices, *, budget=128,seed=37,register=None):
    if not 16<=budget<=512:raise ValueError("Presupuesto de búsqueda fuera de dominio.")
    rng=np.random.default_rng(seed);leaves=tuple(sorted(terminals));cache={};records={}
    def random_tree(depth=0):
        if depth>=3 or rng.random()<.55:return leaves[int(rng.integers(len(leaves)))]
        op=(*UNARY,*BINARY)[int(rng.integers(len(ARITY)))]
        return (op,*(random_tree(depth+1) for _ in range(ARITY[op])))
    def score(tree,method):
        identity=digest(tree)
        if identity in records:return records[identity]["fitness"]
        if nodes(tree)>15:return -1.
        if register:register(identity,tree,method)
        signal=evaluate_formula(tree,terminals,cache)
        ic=rank_ic(signal,target,train_indices)
        fitness=abs(ic)-.001*nodes(tree) if ic is not None else -1.
        records[identity]=dict(id=identity,tree=tree,method=method,training_ic=ic,
            polarity=-1 if ic is not None and ic<0 else 1,fitness=float(fitness),nodes=nodes(tree))
        return float(fitness)
    population=[random_tree() for _ in range(min(24,budget//2))]
    for tree in population:score(tree,"GENETIC_PROGRAMMING")
    def replace(tree,replacement):
        if isinstance(tree,str) or rng.random()<.3:return replacement
        i=int(rng.integers(1,len(tree)));children=list(tree);children[i]=replace(children[i],replacement)
        return tuple(children)
    attempts=0
    while len(records)<budget//2 and attempts<budget*5:
        attempts+=1
        ranked=sorted(population,key=lambda t:score(t,"GENETIC_PROGRAMMING"),reverse=True)[:8]
        parent=ranked[int(rng.integers(len(ranked)))]
        donor=random_tree() if rng.random()<.6 else ranked[int(rng.integers(len(ranked)))]
        child=replace(parent,donor)
        if nodes(child)<=15:
            score(child,"GENETIC_PROGRAMMING");population=(ranked+[child]+population[-15:])[:24]
    @dataclass
    class Node:
        state:tuple
        parent:object=None
        children:list=field(default_factory=list)
        visits:int=0
        total:float=0.
        actions:list=field(default_factory=list)
    # Prefix-token MCTS with one open-slot frontier and bounded tree depth.
    actions=list(leaves)+list(UNARY)+list(BINARY)
    def complete(tokens):
        def parse(index=0,depth=0):
            if index>=len(tokens):
                return random_tree(depth),index
            token=tokens[index];index+=1
            if token in leaves:return token,index
            if depth>=3:return leaves[0],index
            children=[]
            for _ in range(ARITY[token]):
                child,index=parse(index,depth+1);children.append(child)
            return (token,*children),index
        return parse()[0]
    def slots(tokens):
        count=1
        for token in tokens:
            count-=1;count+=ARITY.get(token,0)
            if count==0:break
        return count
    root=Node((),actions=list(actions))
    for _ in range(budget*3):
        if len(records)>=budget:break
        current=root
        while not current.actions and current.children:
            current=max(current.children,key=lambda n:n.total/max(1,n.visits)+1.4*sqrt(log(max(2,current.visits))/max(1,n.visits)))
        if current.actions and len(current.state)<9 and slots(current.state)>0:
            position=int(rng.integers(len(current.actions)));action=current.actions.pop(position)
            state=current.state+(action,)
            child=Node(state,parent=current,actions=list(actions) if slots(state)>0 and len(state)<9 else [])
            current.children.append(child);current=child
        tree=complete(current.state)
        reward=score(tree,"MCTS") if nodes(tree)<=15 else -1.
        while current is not None:
            current.visits+=1;current.total+=reward;current=current.parent
    return dict(version="registered-gp-mcts-1",evaluated=len(records),budget=budget,
        candidates=sorted(records.values(),key=lambda r:(-r["fitness"],r["id"])),
        methods={m:sum(r["method"]==m for r in records.values()) for m in ("GENETIC_PROGRAMMING","MCTS")},
        interpretation="Búsqueda acotada seleccionada solo por entrenamiento; aún requiere validación temporal, costes y control de selección")
