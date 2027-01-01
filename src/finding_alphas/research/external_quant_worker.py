"""JSON-in/JSON-out sandbox for optional third-party analytics; no database access."""
import contextlib
import importlib.metadata as metadata
import io
import json
import sys


def gs_analytics(packet):
    import numpy as np
    import pandas as pd
    from gs_quant.timeseries import volatility, beta, max_drawdown, zscores, Window
    dates=pd.to_datetime(packet["dates"])
    reference=pd.Series(packet["benchmark"],index=dates,dtype=float)
    result={}
    for symbol,values in packet["prices"].items():
        series=pd.Series(values,index=dates,dtype=float)
        def last(v):
            x=float(v.dropna().iloc[-1]);return x if np.isfinite(x) else None
        observed_vol=last(volatility(series,Window(63,63),annualization_factor=252))
        result[symbol]=dict(volatility63=observed_vol/100 if observed_vol is not None else None,
            beta126=last(beta(series,reference,Window(126,126))),
            drawdown=last(max_drawdown(series)),price_zscore63=last(zscores(series,Window(63,63))))
    return dict(status="OFFLINE_ANALYTICS_COMPUTED",library_version=metadata.version("gs-quant"),
        metrics=result,volatility_units="FRACTION_PER_YEAR",data_currency="EUR",observations=len(dates),
        remote_pricing="MARQUEE_ENTITLEMENTS_REQUIRED_NOT_CONNECTED",operational=False)


def finrl_benchmark(packet):
    """Use the upstream environment, bypassing FinRL's eager broker imports."""
    import importlib.util
    import gymnasium as gym
    import numpy as np
    import pandas as pd
    import torch
    from stable_baselines3 import PPO
    torch.set_num_threads(1)
    source=metadata.distribution("finrl").locate_file("finrl/meta/env_stock_trading/env_stocktrading.py")
    spec=importlib.util.spec_from_file_location("finrl_stock_environment",source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    symbols=sorted(packet["prices"])[:4];dates=packet["dates"]
    split=int(.7*len(dates))
    if split<126 or len(dates)-split<42:return dict(status="INSUFFICIENT_FINRL_PANEL",operational=False)
    def environment(start,end):
        # This upstream version expects a tradability flag in the first technical
        # slot. Zero means tradable in this daily simulation, not verified venue status.
        rows=[dict(date=dates[t],tic=s,close=packet["prices"][s][t],trade_disabled=0) for t in range(start,end) for s in symbols]
        frame=pd.DataFrame(rows);frame.index=np.repeat(np.arange(end-start),len(symbols))
        n=len(symbols)
        raw=module.StockTradingEnv(df=frame,stock_dim=n,hmax=20,initial_amount=100000,
            num_stock_shares=[0]*n,buy_cost_pct=[.002]*n,sell_cost_pct=[.002]*n,
            reward_scaling=1e-4,state_space=1+3*n,action_space=n,tech_indicator_list=["trade_disabled"],
            make_plots=False,print_verbosity=100000000)
        class LaggedCapped(gym.Wrapper):
            def normalize(self,observation):
                base=np.array([packet["prices"][s][0] for s in symbols])
                obs=np.array(observation,dtype=np.float32,copy=True)
                obs[0]/=100000;obs[1:n+1]/=base;obs[n+1:2*n+1]*=base/100000
                return obs
            def reset(self,**kwargs):
                self.pending=np.zeros(n,dtype=np.float32)
                observation,info=self.env.reset(**kwargs)
                return self.normalize(observation),info
            def step(self,action):
                # Observation at close t may only trade at a later close.
                execute=self.pending.copy();self.pending=np.clip(action,-1,1).copy()
                state=self.env.state;cash=float(state[0])
                prices=np.array(state[1:n+1]);held=np.array(state[n+1:2*n+1])
                nav=cash+prices@held
                units=np.trunc(execute*20)
                units=np.maximum(units,-held)
                cash_after_sells=cash+float((-np.minimum(units,0)*prices*.998).sum())
                budget=max(0,cash_after_sells-.05*nav)
                for i in range(n):
                    if units[i]>0:
                        room=max(0,np.floor(.155*nav/prices[i])-held[i])
                        units[i]=min(units[i],room,np.floor(budget/(prices[i]*1.002)))
                        budget-=units[i]*prices[i]*1.002
                observation,reward,terminated,truncated,info=self.env.step((units/20).astype(np.float32))
                return self.normalize(observation),reward,terminated,truncated,info
        return LaggedCapped(raw)
    train=environment(0,split);test=environment(split,len(dates))
    steps=min(2048,max(256,int(packet.get("steps",512))))
    model=PPO("MlpPolicy",train,n_steps=64,batch_size=32,n_epochs=2,seed=53,device="cpu",verbose=0,
        policy_kwargs=dict(net_arch=dict(pi=[32,32],vf=[32,32])))
    model.learn(total_timesteps=steps)
    observation,_=test.reset(seed=53);finished=False
    while not finished:
        action,_=model.predict(observation,deterministic=True)
        observation,_,terminated,truncated,_=test.step(action);finished=terminated or truncated
    values=np.asarray(test.unwrapped.asset_memory,dtype=float)
    returns=values[1:]/values[:-1]-1
    return dict(status="FINRL_SHADOW_BENCHMARK",operational=False,library_version=metadata.version("finrl"),
        engine="FINRL_STOCK_ENV_SB3_PPO",steps=steps,symbols=symbols,training_end=dates[split-1],test_start=dates[split],
        test_return=float(values[-1]/values[0]-1),test_volatility=float(np.std(returns)*np.sqrt(252)),
        execution_lag_sessions=1,test_trades=int(test.unwrapped.trades),
        artifact={k:v.detach().cpu().numpy().tolist() for k,v in model.policy.state_dict().items()},
        limitations=["Benchmark diario con orden retrasada un cierre; datos retrospectivos sin universo histórico completo.",
            "Coste supuesto 0,2% por lado; no reproduce fiscalidad, acciones corporativas ni mandato completo del libro.",
            "Mantiene límites de concentración al comprar; no se promueve como gestor ni prueba de alpha."])


def main():
    # Configure before importing numerical or neural packages.
    from finding_alphas.runtime import configure_environment
    configure_environment()
    try:
        packet=json.loads(sys.stdin.read(2_000_000))
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            if packet["engine"]=="gs_quant":result=gs_analytics(packet)
            elif packet["engine"]=="finrl":result=finrl_benchmark(packet)
            else:raise ValueError("Unknown engine")
        print(json.dumps(result,allow_nan=False))
    except Exception as exc:
        print(json.dumps(dict(status="OPTIONAL_ENGINE_UNAVAILABLE",reason=type(exc).__name__,operational=False)))
        return 2
    return 0


if __name__=="__main__":raise SystemExit(main())
