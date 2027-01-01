"""Indicators and holdout diagnostics on one dated EUR panel."""
from importlib.metadata import PackageNotFoundError, version
import warnings

import numpy as np

from .risk import SESSIONS_PER_YEAR


PACKAGES = ("polars","TA-Lib","scipy","statsmodels","arch","PyPortfolioOpt","Riskfolio-Lib")
BENCHMARK_METHODS = ("TA_LIB","ARIMA","GARCH","PYPFOPT","RISKFOLIO")


def numerical_packages():
    packages = {}
    for name in PACKAGES:
        try:
            packages[name]=version(name)
        except PackageNotFoundError:
            packages[name]=None
    return packages


def technical_indicators(symbols, closes, last_session):
    try:
        import talib
    except (ImportError,OSError):
        return dict(status="DEPENDENCY_UNAVAILABLE",engine="TA-Lib")
    assets = {}
    for i,symbol in enumerate(symbols):
        series = np.ascontiguousarray(closes[:,i],dtype=np.float64)
        upper,_,lower = talib.BBANDS(series,timeperiod=20)
        macd,signal,_ = talib.MACD(series)
        assets[symbol] = dict(rsi14=float(talib.RSI(series,timeperiod=14)[-1]),
                              ema20=float(talib.EMA(series,timeperiod=20)[-1]),
                              macd=float(macd[-1]),macd_signal=float(signal[-1]),
                              bollinger_lower=float(lower[-1]),bollinger_upper=float(upper[-1]))
    return dict(status="RESEARCH_ONLY",engine="TA-Lib",as_of_session=str(last_session),assets=assets,
                interpretation="Indicadores sobre cierres en EUR de sesiones comunes ya observadas.")


def time_series_models(train, test):
    """Rolling one-step forecasts, with parameters frozen before the holdout."""
    results = {}
    try:
        from statsmodels.tsa.arima.model import ARIMA

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fit = ARIMA(train*100,order=(1,0,1)).fit(method_kwargs={"maxiter":100})
        prediction = np.asarray(fit.extend(test*100).fittedvalues)/100
        if not fit.mle_retvals.get("converged") or not np.isfinite(prediction).all():
            raise ValueError("ARIMA did not converge")
        results["ARIMA"] = dict(status="RESEARCH_ONLY",engine="statsmodels",order=[1,0,1],
            test_mse=float(np.mean((test-prediction)**2)),baseline_test_mse=float(np.mean(test**2)))
    except (ImportError,OSError):
        results["ARIMA"] = dict(status="DEPENDENCY_UNAVAILABLE",engine="statsmodels")
    except (ValueError,np.linalg.LinAlgError):
        results["ARIMA"] = dict(status="FIT_FAILED",engine="statsmodels")

    try:
        from arch import arch_model

        if np.std(train)<1e-8:
            raise ValueError("Constant training series")
        scaled = train*100
        fit = arch_model(scaled,mean="Zero",vol="GARCH",p=1,q=1,rescale=False).fit(disp="off",show_warning=False)
        initial = float(fit.forecast(horizon=1).variance.iloc[-1,0])
        omega,alpha,beta = (float(fit.params[name]) for name in ("omega","alpha[1]","beta[1]"))
        if fit.convergence_flag or not np.isfinite([initial,omega,alpha,beta]).all() or alpha+beta>=1:
            raise ValueError("GARCH did not converge to a stable process")
        forecasts = []
        variance = initial
        actual = (test*100)**2
        for squared in actual:
            forecasts.append(max(variance,1e-10))
            variance = omega+alpha*squared+beta*variance
        baseline = max(float(np.mean(scaled**2)),1e-10)
        forecasts = np.asarray(forecasts)
        results["GARCH"] = dict(status="RESEARCH_ONLY",engine="arch",order=[1,1],
            test_qlike=float(np.mean(actual/forecasts+np.log(forecasts))),
            baseline_test_qlike=float(np.mean(actual/baseline+np.log(baseline))),
            last_forecast_annual_volatility=float(np.sqrt(variance*SESSIONS_PER_YEAR)/100))
    except (ImportError,OSError):
        results["GARCH"] = dict(status="DEPENDENCY_UNAVAILABLE",engine="arch")
    except (ValueError,RuntimeError,np.linalg.LinAlgError):
        results["GARCH"] = dict(status="FIT_FAILED",engine="arch")
    return results


def _holdout_curve(weights, test_prices):
    wealth = (test_prices/test_prices[0])@weights
    increments = wealth[1:]/wealth[:-1]-1
    return dict(total_return=float(wealth[-1]-1),annualized_volatility=float(np.std(increments,ddof=1)*np.sqrt(SESSIONS_PER_YEAR)),
                max_drawdown=float(np.min(wealth/np.maximum.accumulate(wealth)-1)))


def _valid_weights(weights, count, upper=1.):
    weights = np.asarray(weights,dtype=float).reshape(-1)
    if (len(weights)!=count or not np.isfinite(weights).all() or min(weights)<-1e-6
            or max(weights)>upper+1e-6 or abs(weights.sum()-1)>1e-5):
        raise ValueError("Infeasible weights")
    return weights.clip(0,upper)/weights.clip(0,upper).sum()


def compare_allocations(symbols, train, test_prices):
    if len(symbols)<2:
        return {key:dict(status="INSUFFICIENT_ASSETS") for key in ("PYPFOPT","RISKFOLIO")}
    try:
        from pandas import DataFrame
        from cvxpy.error import SolverError
    except (ImportError,OSError):
        return {key:dict(status="DEPENDENCY_UNAVAILABLE") for key in ("PYPFOPT","RISKFOLIO")}
    frame = DataFrame(train,columns=symbols)
    count = len(symbols)
    equal = _holdout_curve(np.full(count,1/count),test_prices)
    results = {}
    try:
        from pypfopt import EfficientFrontier, risk_models
        from pypfopt.exceptions import OptimizationError

        covariance = risk_models.CovarianceShrinkage(frame,returns_data=True,frequency=SESSIONS_PER_YEAR).ledoit_wolf()
        means = frame.mean()*SESSIONS_PER_YEAR
        cap = max(.35,1/count)
        lowest = EfficientFrontier(means,covariance,weight_bounds=(0,cap),solver="CLARABEL")
        lowest.min_volatility()
        weights = _valid_weights(lowest.weights,count,cap)
        low_return = float(weights@means)
        budget = np.minimum(cap,np.maximum(0,1-cap*np.arange(count)))
        high_return = float(np.sort(means)[::-1]@budget)
        frontier = [dict(train_return=low_return,train_volatility=float(np.sqrt(weights@covariance@weights)))]
        for fraction in (.25,.5,.75):
            target = low_return+fraction*(high_return-low_return)
            if target<=low_return+1e-8:
                break
            model = EfficientFrontier(means,covariance,weight_bounds=(0,cap),solver="CLARABEL")
            model.efficient_return(target)
            candidate = _valid_weights(model.weights,count,cap)
            frontier.append(dict(train_return=float(candidate@means),train_volatility=float(np.sqrt(candidate@covariance@candidate))))
        results["PYPFOPT"]=dict(status="RESEARCH_ONLY",engine="PyPortfolioOpt",weights=dict(zip(symbols,weights.tolist())),
            weight_cap=cap,frontier=frontier,holdout=_holdout_curve(weights,test_prices),equal_weight_holdout=equal)
    except (ImportError,OSError):
        results["PYPFOPT"]=dict(status="DEPENDENCY_UNAVAILABLE",engine="PyPortfolioOpt")
    except (ValueError,ArithmeticError,SolverError,np.linalg.LinAlgError,OptimizationError):
        results["PYPFOPT"]=dict(status="FIT_FAILED",engine="PyPortfolioOpt")
    try:
        import riskfolio as rp

        portfolio = rp.Portfolio(returns=frame)
        portfolio.solvers = ["CLARABEL"]
        portfolio.assets_stats(method_mu="hist",method_cov="ledoit")
        fitted = portfolio.rp_optimization(model="Classic",rm="MV",rf=0)
        if fitted is None:
            raise ValueError("No risk-parity solution")
        weights = _valid_weights(fitted.reindex(symbols).to_numpy(),count)
        marginal = np.asarray(portfolio.cov)@weights
        contributions = weights*marginal
        if contributions.sum()<=1e-16 or np.max(np.abs(contributions/contributions.sum()-1/count))>.05:
            raise ValueError("Risk contribution mismatch")
        results["RISKFOLIO"]=dict(status="RESEARCH_ONLY",engine="Riskfolio-Lib",weights=dict(zip(symbols,weights.tolist())),
            variance_contributions=dict(zip(symbols,(contributions/contributions.sum()).tolist())),
            holdout=_holdout_curve(weights,test_prices),equal_weight_holdout=equal)
    except (ImportError,OSError):
        results["RISKFOLIO"]=dict(status="DEPENDENCY_UNAVAILABLE",engine="Riskfolio-Lib")
    except (ValueError,ArithmeticError,SolverError,np.linalg.LinAlgError):
        results["RISKFOLIO"]=dict(status="FIT_FAILED",engine="Riskfolio-Lib")
    return results
