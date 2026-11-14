"""Conditional derivative research above the shared warrant/curve/risk core.

Q exercise probabilities are pricing quantities. Historical bootstrap P scenarios
are explicitly assumptions about a repeated past regime, not calibrated forecasts.
Listed equity options, when requested, are references and never called warrants.
"""
from dataclasses import replace
from datetime import datetime, timezone
import math
import numpy as np
from scipy.stats import norm, t as student_t

from financial_core.conventions import DiscountCurve
from financial_core.market_statistics import clean_history, market_statistics
from financial_core.pricing import bsm
from financial_core.risk import loss_risk
from financial_core.warrants import WarrantContract, american_price, binomial_price
from valuation.serialization import jsonable


def _probability(spot,threshold,time,vol,curve,q,kind):
    if threshold<=0:return 1. if kind=="call" else 0.
    d2=(math.log(spot/threshold)-math.log(float(curve.discount(time)))-q*time-.5*vol*vol*time)/(vol*math.sqrt(time))
    return float(norm.cdf(d2 if kind=="call" else -d2))


def _european_mc(c,i,curve,paths,seed):
    """Antithetic GBM, stock control fitted on an independent pilot sample."""
    rng=np.random.default_rng(seed)
    s,v,t=i["spot"],i["volatility"],c.time_years
    df=float(curve.discount(t));dq=math.exp(-i["dividend_yield"]*t)
    scale=c.settlement_per_underlying_fx/c.parity
    sign=1 if c.kind=="call" else -1
    def paired(z):
        z=np.column_stack([z,-z])
        terminal=s*np.exp(-math.log(df)-i["dividend_yield"]*t-.5*v*v*t+v*math.sqrt(t)*z)
        payoff=np.maximum(sign*(terminal-c.strike),0)*df*scale
        stock=terminal*df*scale
        return payoff.mean(axis=1),stock.mean(axis=1)
    pilot_y,pilot_x=paired(rng.standard_normal(1024))
    variance=float(np.var(pilot_x,ddof=1))
    beta=float(np.cov(pilot_x,pilot_y,ddof=1)[0,1]/variance) if variance>1e-24 else 0.
    n=max(500,int(paths)//2)
    y,x=paired(rng.standard_normal(n))
    samples=y-beta*(x-s*dq*scale)
    estimate=float(samples.mean());se=float(samples.std(ddof=1)/np.sqrt(n))
    half=float(student_t.ppf(.975,n-1))*se
    return dict(model="GBM Monte Carlo / antithetic + independent-pilot stock control",exercise="european",
                price=estimate,standard_error=se,ci95=[estimate-half,estimate+half],paths=2*n,pilot_paths=2048,
                control_beta=beta,seed=seed,
                qualification="Numerical sampling interval for a European Q price, not a market-price confidence interval. American early exercise is not priced by this simulation.")


def _historical_probabilities(c,i,history,paths,seed):
    if not history:return dict(status="UNAVAILABLE",reason="No dated underlying history",models=[])
    frame=clean_history(history)
    n=int(round(c.time_years*252))
    if n<1 or n>756:return dict(status="UNSUPPORTED_HORIZON",horizon_sessions=n,models=[],reason="Historical expiry scenarios require 1..756 approximate trading sessions; no intraday or longer-horizon probability is invented")
    if len(frame)<253:return dict(status="INSUFFICIENT_HISTORY",observations=len(frame),models=[],reason="At least 252 daily returns required")
    gaps=frame.date.diff().dt.total_seconds().dropna()/86400
    if gaps.median()>3 or gaps.max()>14:return dict(status="IRREGULAR_HISTORY",models=[],reason="Daily trading history required")
    raw=np.diff(np.log(frame.close.to_numpy(float)))[-1260:]
    if np.any(abs(np.expm1(raw))>.5):return dict(status="STRUCTURAL_BREAK_REVIEW",models=[],reason="Reconcile corporate actions/units before historical scenarios")
    rng=np.random.default_rng(seed+17);block=5;draws=[]
    # Shared draws make the effect of drift assumptions directly comparable.
    for first in range(0,paths,512):
        count=min(512,paths-first)
        starts=rng.integers(0,len(raw)-block+1,size=(count,math.ceil(n/block)))
        idx=(starts[:,:,None]+np.arange(block)).reshape(count,-1)[:,:n]
        draws.append(raw[idx].sum(axis=1))
    cumulative=np.concatenate(draws)
    scale=c.settlement_per_underlying_fx/c.parity
    sign=1 if c.kind=="call" else -1
    premium=i.get("ask") if i.get("ask") is not None else i["theoretical_price"]
    models=[]
    for name,adjustment,definition in [
        ("Repeated historical mean",0.,"Five-session block bootstrap of the last up to 1260 observed log returns, retaining their historical mean"),
        ("Zero mean log-return sensitivity",n*float(raw.mean()),"Same block draws after subtracting the observed mean log return; this is not a price martingale")]:
        terminal=i["spot"]*np.exp(cumulative-adjustment)
        if not np.isfinite(terminal).all():return dict(status="NUMERICAL_RANGE_ERROR",models=[],reason="Historical extrapolation exceeds numerical range")
        payoff=np.maximum(sign*(terminal-c.strike),0)*scale
        pnl=(payoff-premium)*i["quantity"]
        risk=loss_risk(pnl,.95)
        profits=int(np.sum(pnl>0));p=profits/paths
        # Wilson interval quantifies Monte Carlo counting noise only.
        z=1.959963984540054;den=1+z*z/paths
        center=(p+z*z/(2*paths))/den;half=z*math.sqrt(p*(1-p)/paths+z*z/(4*paths*paths))/den
        models.append(dict(name=name,itm=float(np.mean(sign*(terminal-c.strike)>0)),profit_at_expiry=p,
            sampling_profit_ci95=[max(0.,center-half),min(1.,center+half)],expected_pnl=float(pnl.mean()),median_pnl=float(np.median(pnl)),
            var95=risk["var_loss"],es95=risk["expected_shortfall_loss"],terminal_spot_percentiles=np.quantile(terminal,[.05,.25,.5,.75,.95]).tolist(),
            pnl_percentiles=np.quantile(pnl,[.05,.25,.5,.75,.95]).tolist(),definition=definition))
    return dict(status="CONDITIONAL_SCENARIOS",horizon_sessions=n,paths=paths,models=models,
        history_start=frame.date.iloc[-min(len(frame),1261)].date().isoformat(),history_end=frame.date.iloc[-1].date().isoformat(),
        entry_basis="observed ask" if i.get("ask") is not None else "theoretical premium assumption",
        definition="Unvalidated repeated-regime assumptions under P; not a forecast probability. Counting intervals exclude parameter, regime and model uncertainty. Holding to expiry only, including for American contracts. Fixed FX, no funding or fees.")


def build_derivatives_research(envelope,history=None,*,seed=42,paths=10000):
    if not isinstance(paths,int) or not 1000<=paths<=50000:raise ValueError("Research paths 1000..50000 required")
    c=WarrantContract(**envelope["contract"]);i=dict(envelope["inputs"]);r=envelope["result"]
    s,v,t=i["spot"],i["volatility"],c.time_years
    curve=DiscountCurve.flat(i["zero_rate"],c.underlying_currency)
    scale=c.settlement_per_underlying_fx/c.parity;q=i["dividend_yield"]
    euro=bsm(s,c.strike,t,v,curve,q,c.kind)["price"]*scale
    comparisons=[dict(model="BSM European / exact",exercise="european",price=euro,
                      difference_to_contract=euro-r["theoretical_price"],qualification="Same constant volatility, curve, dividends and FX/parity; no early exercise")]
    for steps in (250,500,1000):
        try:
            tree=binomial_price(s,c.strike,t,v,curve,c.kind,q,american=False,steps=steps)*scale
            comparisons.append(dict(model="European recombining tree",exercise="european",price=tree,steps=steps,
                                    difference_to_contract=tree-r["theoretical_price"],difference_to_bsm=tree-euro,
                                    qualification="Raw European payoff-grid discretization; displayed for independent convergence comparison"))
        except ValueError as exc:
            comparisons.append(dict(model="European recombining tree",exercise="european",price=None,status="UNAVAILABLE",steps=steps,qualification=str(exc)))
    if c.exercise_style=="american":
        comparisons.append(dict(model=r["model"],exercise="american",price=r["theoretical_price"],steps=r.get("pricing_steps"),
                                exercise_premium=r.get("early_exercise_premium"),difference_to_contract=0.,
                                qualification="BSM plus identical-lattice American/European early-exercise premium, or exact no-early-exercise theorem"))
    mc=_european_mc(c,i,curve,paths,seed);mc["difference_to_contract"]=mc["price"]-r["theoretical_price"]
    mc["difference_to_bsm"]=mc["price"]-euro;comparisons.append(mc)
    spots=np.linspace(.6*s,1.4*s,21)
    lower=.5*v;upper=max(v,min(5.,1.5*v))
    vols=np.r_[np.linspace(lower,v,6),np.linspace(v,upper,6)[1:]]
    times=np.linspace(min(t,max(min(t/10,1/252),1e-12)),t,12)
    steps=200
    def price(spot,vol,time,risk=False):
        if c.exercise_style=="european":
            value=bsm(spot,c.strike,time,vol,curve,q,c.kind)
        else:value=american_price(spot,c.strike,time,vol,curve,c.kind,q,steps=steps,return_risk=True)
        return value if risk else value["price"]*scale
    surface=np.array([[price(float(x),float(y),t) for x in spots] for y in vols])
    time_surface=np.array([[price(float(x),v,float(tt)) for x in spots] for tt in times])
    premium=i.get("ask") if i.get("ask") is not None else r["theoretical_price"]
    sign=1 if c.kind=="call" else -1
    scenarios=[]
    for x in spots:
        point=price(float(x),v,t,True)
        scenarios.append(dict(spot=float(x),price=point["price"]*scale,intrinsic=max(sign*(float(x)-c.strike),0)*scale,
            delta=point["delta"]*scale,gamma=point["gamma"]*scale,pnl_vs_entry=(point["price"]*scale-premium)*i["quantity"]))
    term=[]
    for tt in times:
        val=price(s,v,float(tt));dt=min(1/365,float(tt)*.1)
        theta=(price(s,v,float(tt-dt))-val)/(dt*365)
        term.append(dict(time_years=float(tt),price=val,theta_per_day=theta))
    breakeven=c.strike+sign*premium/scale
    pq=dict(measure="Q",itm=_probability(s,c.strike,t,v,curve,q,c.kind),
            profit_at_expiry=_probability(s,breakeven,t,v,curve,q,c.kind),break_even=breakeven,
            definition="European terminal lognormal Q probabilities at contractual expiry. Pricing-measure quantities, not real-world likelihood of a profitable investment. Nominal premium, fixed FX, no fees/funding; does not model an American optimal stopping policy.")
    i["theoretical_price"]=r["theoretical_price"]
    historic=_historical_probabilities(c,i,history,paths,seed)
    observed_mid=(i["bid"]+i["ask"])/2 if i.get("bid") is not None else None
    return jsonable(dict(model_comparison=comparisons,probabilities=dict(q=pq,p_historical=historic),
        surface=dict(spots=spots.tolist(),volatilities=vols.tolist(),prices=surface.tolist(),times_years=times.tolist(),time_prices=time_surface.tolist(),
            pricing_steps=steps if c.exercise_style=="american" else None,
            definition="Theoretical conditional price per warrant. Rows are volatility or remaining time, columns are spot. American grid uses 200-step premium control; final contract price uses its separately declared refinement."),
        spot_scenarios=scenarios,term_structure=term,
        diagnostics=dict(surface_anchor_error=float(price(s,v,t)-r["theoretical_price"]),european_exact=euro,
            early_exercise_premium=r.get("early_exercise_premium",0),market_mid=observed_mid,
            theory_minus_mid=None if observed_mid is None else r["theoretical_price"]-observed_mid,
            theory_minus_ask=None if i.get("ask") is None else r["theoretical_price"]-i["ask"],
            theory_minus_mid_fraction=None if not observed_mid else r["theoretical_price"]/observed_mid-1,
            position_value=r["theoretical_price"]*i["quantity"],
            point_move_linear_pnl=r["delta_per_warrant"]*i["quantity"],
            one_percent_move_linear_pnl=r["delta_per_warrant"]*i["quantity"]*s*.01,
            vega_position_per_vol_point=r["vega_per_vol_point"]*i["quantity"],
            maximum_premium_loss=premium*i["quantity"],
            market_deviation_qualification="Model residual, not an arbitrage opportunity; stale quotes, issuer credit, spread, volatility surface and contract details can explain deviations",
            effective_annual_zero_rate=i["zero_rate"],equivalent_continuous_zero_rate=-math.log(float(curve.discount(t)))/t,
            fx_status="SAME_CURRENCY" if c.underlying_currency==c.settlement_currency else "CONSTANT_FX_ASSUMPTION_NOT_QUANTO"),
        definitions=["Zero rate is annual effective; dividend yield is continuous. Volatility is annualized log volatility.",
            "A contract is hypothetical unless its issuer terms and bid/ask are provided and checked. Listed equity options are not bank warrants.",
            "Greeks, theoretical surfaces, Q pricing probabilities and historical P scenarios answer different questions and are not blended into a prediction."],
        seed=seed,paths=paths))


def _option_references(ticker,spot):
    try:
        import yfinance as yf
        from data.fetcher import _YAHOO_LOCK
        with _YAHOO_LOCK:
            instrument=yf.Ticker(ticker)
            expiries=list(instrument.options)
            if not expiries:return dict(status="UNAVAILABLE",contracts=[],expiries=[],source="Yahoo listed equity options",reason="No listed option expiries returned")
            chain=instrument.option_chain(expiries[0])
        contracts=[]
        for kind,frame in [("call",chain.calls),("put",chain.puts)]:
            for row in frame.to_dict("records"):
                strike=float(row["strike"])
                if not .5*spot<=strike<=1.5*spot:continue
                def num(key):
                    try:
                        value=row.get(key)
                        return float(value) if value is not None and np.isfinite(float(value)) else None
                    except (ValueError,TypeError):return None
                stamp=row.get("lastTradeDate")
                bid,ask,iv=num("bid"),num("ask"),num("impliedVolatility")
                quote_ok=bid is not None and ask is not None and ask>0 and 0<=bid<=ask
                contracts.append(dict(option_symbol=row.get("contractSymbol"),kind=kind,strike=strike,expiry=expiries[0],
                    bid=bid,ask=ask,last_price=num("lastPrice"),implied_volatility=iv,
                    quote_status="INDICATIVE_UNTIMESTAMPED_BID_ASK" if quote_ok else "NO_VALID_BID_ASK",
                    iv_status="PROVIDER_REFERENCE_ONLY" if quote_ok and iv is not None and .005<=iv<=5 else "UNUSABLE_OR_UNQUOTED",
                    volume=num("volume"),open_interest=num("openInterest"),last_trade=stamp.isoformat() if hasattr(stamp,"isoformat") else str(stamp)))
        return dict(status="OK" if contracts else "EMPTY",contracts=contracts[:120],expiries=expiries,
            source="Yahoo listed equity option chain",retrieved_at=datetime.now(timezone.utc).isoformat(),
            definition="Exchange-listed equity options, NOT bank warrants. Provider IV and last trade may be delayed; nearest listed expiry may differ from the warrant maturity. Not automatically used as a calibrated warrant surface.")
    except Exception as exc:
        return dict(status="UNAVAILABLE",contracts=[],expiries=[],source="Yahoo listed equity options",reason=type(exc).__name__+": "+str(exc)[:160])


def underlying_research(ticker,*,include_options=False,refresh=False):
    from data.company_data import load_company_data
    snapshot=load_company_data(ticker,refresh=refresh);data=snapshot.data
    if not data.get("price"):raise ValueError("No underlying market observation available")
    history=data.get("price_history",[])
    try:quant=market_statistics(history,spot=data["price"],paths=1000)
    except ValueError as exc:quant=dict(status="UNAVAILABLE",reason=str(exc))
    options=_option_references(ticker,data["price"]) if include_options else dict(status="NOT_REQUESTED",contracts=[],expiries=[],source="Yahoo listed equity options",definition="Optional option-chain comparison; these contracts are not issuer bank warrants")
    return jsonable(dict(ticker=ticker,name=data.get("company",ticker),price=data["price"],currency=data.get("currency"),
        quote_metadata=data.get("quote_metadata",{}),quote_quality=data.get("quote_quality",{}),history=history,
        metrics=quant.get("metrics",{}),quant=quant,profile=data.get("company_profile",{}),options=options,
        sources=data.get("sources",[]),warnings=list(snapshot.warnings),rf=None,dividend_yield=data.get("fundamentals",{}).get("dividend_yield")))
