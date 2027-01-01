"""Independent reconciliations and deterministic quantitative analysis of frozen evidence."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, localcontext
from math import fsum
import re

import numpy as np
from numpy.typing import NDArray
import pandas as pd
from scipy import optimize, stats
import statsmodels.api as sm
from statsmodels.stats.diagnostic import breaks_cusumolsresid, het_breuschpagan
from statsmodels.stats.outliers_influence import variance_inflation_factor
from statsmodels.stats.stattools import durbin_watson
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.seasonal import STL

from finding_alphas.portfolio.allocation import Candidate, optimize as allocate
from finding_alphas.research.risk import matrix, replay


SEED = 42
BOOTSTRAPS = 10_000
FIT_BOOTSTRAPS = 299
BLOCK = 5
FORECAST_HOLDOUT = 60
MILLION = 1_000_000
PERCENTILES = (5, 10, 25, 50, 75, 90, 95, 99)
LEVELS = (.90, .95, .99)
MISSING = "[DATO NO DISPONIBLE EN EL DOCUMENTO]"


@dataclass(frozen=True)
class DCF:
    """FCFF inputs in reporting currency, with rate parameters in fractional units."""

    revenue: float
    growth: float
    margin: float
    tax: float
    reinvestment: float
    rate: float
    terminal_growth: float
    years: int
    net_debt: float
    shares: float

    def present_value(self) -> tuple[np.ndarray, float, float]:
        """Recalculate the explicit FCFF, discounted terminal and enterprise values."""
        t = np.arange(1, self.years+1)
        flows = self.revenue * (1+self.growth)**t * (self.margin*(1-self.tax)-self.reinvestment)
        explicit = flows / (1+self.rate)**t
        terminal = explicit[-1] * (1+self.terminal_growth)/(self.rate-self.terminal_growth)
        return explicit, float(terminal), float(explicit.sum()+terminal)

    def via_decimal(self) -> tuple[list[Decimal], Decimal, Decimal]:
        """Recalculate in decimal arithmetic using a recurrence for sales and discount factors."""
        with localcontext() as ctx:
            ctx.prec = 45
            sales, growth, margin, tax, investment, rate, terminal = map(Decimal, map(str, (
                self.revenue,self.growth,self.margin,self.tax,self.reinvestment,self.rate,self.terminal_growth)))
            factor = Decimal(1)
            result = []
            for _ in range(self.years):
                sales *= 1 + growth
                factor /= 1 + rate
                result.append(sales * (margin - margin*tax - investment) * factor)
            tv = result[-1] / (rate-terminal) * (1+terminal)
            return result, tv, sum(result, tv)

    def via_series(self) -> float:
        """Evaluate the finite geometric series of discounted cash flows in closed form."""
        multiplier = (1+self.growth)/(1+self.rate)
        power = multiplier**self.years
        annuity = self.years if multiplier == 1 else multiplier*(1-power)/(1-multiplier)
        base_flow = self.revenue * (self.margin*(1-self.tax)-self.reinvestment)
        return base_flow * (annuity + power*(1+self.terminal_growth)/(self.rate-self.terminal_growth))

    def price(self) -> float:
        """Convert independently calculated enterprise value into value per share."""
        return (self.via_series()-self.net_debt)/self.shares


class Checks:
    """Append reproducible comparisons and fail on an unclassified numeric mismatch."""

    def __init__(self):
        self.rows: list[dict] = []

    def add(self, symbol: str, location: str, quantity: str, expected, calculations: tuple,
            *, tolerance: float = 1e-9, displayed: str = "", unit: str = "ratio") -> None:
        left, middle, right = calculations
        if isinstance(expected, str):
            passed = expected == left == middle == right
        else:
            passed = all(np.isclose(float(expected), float(value), atol=tolerance, rtol=1e-12) for value in calculations)
        self.rows.append(dict(symbol=symbol, location=location, quantity=quantity, unit=unit,
                              original=expected, printed=displayed, python_1=left, python_2=middle,
                              python_3=right, state="PASS" if passed else "CONFLICT"))

    def require_no_conflicts(self) -> None:
        conflicts = [row for row in self.rows if row["state"] == "CONFLICT"]
        if conflicts:
            raise ValueError(f"Validaciones con diferencias: {conflicts[:6]}")


def filing_row(text: str, label: str, length: int, *, occurrence: int = 0) -> list[int]:
    """Read a line of integer values from the position-preserving 10-K extract."""
    normalized = " ".join(text.replace("\u00a0", " ").split())
    number = r"(?:\(?\d[\d,]*\)?|—)"
    match = list(re.finditer(re.escape(label) + rf" ((?:\$?\s*{number}\s*){{{length}}})", normalized))
    tokens = re.findall(number, match[occurrence][1])
    return [0 if token == "—" else int(token.replace(",", "").replace("(", "-").replace(")", "")) for token in tokens]


def issuer_inputs(external: dict) -> dict:
    """Extract comparable primary-source rows and signed amounts in millions of USD."""
    pages = external["filing_pages"]
    flow = pages["39"]
    securities = (filing_row(pages["37"], "Marketable securities", 2),
                  filing_row(pages["37"], "Marketable securities", 2, occurrence=1))
    categories = {name:filing_row(pages["42"], name, 3) for name in (
        "iPhone", "Mac", "iPad", "Wearables, Home and Accessories", "Services (1)")}
    values = {
        key:filing_row(pages[page], label, count) for key, page, label, count in (
            ("revenue","35","Total net sales",3), ("cost_sales","35","Total cost of sales",3),
            ("gross_profit","35","Gross margin",3), ("opex","35","Total operating expenses",3),
            ("ebit","35","Operating income",3), ("other_income","35","Other income/(expense), net",3),
            ("pretax_income","35","Income before provision for income taxes",3),
            ("tax","35","Provision for income taxes",3), ("net_income","35","Net income",3),
            ("assets","37","Total assets",2), ("liabilities","37","Total liabilities",2),
            ("equity","37","Total shareholders’ equity",2),
            ("cfo","39","Cash generated by operating activities",3),
            ("depreciation","39","Depreciation and amortization",3),
            ("capex","39","Payments for acquisition of property, plant and equipment",3),
            ("sbc","39","Share-based compensation expense",3),
            ("cash","37","Cash and cash equivalents",2),
            ("current_assets","37","Total current assets",2), ("current_liabilities","37","Total current liabilities",2),
            ("cash_change","39","Increase/(Decrease) in cash, cash equivalents, and restricted cash and cash equivalents",3),
            ("cfi","39","Cash generated by/(used in) investing activities",3),
            ("cff","39","Cash used in financing activities",3))}
    values["capex"] = [-x for x in values["capex"]]
    values["debt"] = [sum(parts) for parts in zip(filing_row(pages["37"], "Commercial paper", 2),
                     filing_row(pages["37"], "Term debt", 2), filing_row(pages["37"], "Term debt", 2, occurrence=1))]
    share_match = re.search(r"([\d,]+)\s+shares of common stock were issued and outstanding", " ".join(pages["2"].split()))
    shares = int(share_match[1].replace(",", ""))
    maturity = [int(value) for value in re.search(
        r"expects (\d+)% of total deferred revenue to be realized in less than a year, (\d+)% within one-to-two years, "
        r"(\d+)% within two-to-three years and (\d+)% in greater than three years", " ".join(pages["42"].split())).groups()]
    assert sum(maturity) == 100
    assert values["cash_change"] == [sum(line) for line in zip(values["cfo"],values["cfi"],values["cff"])]
    return {"values":values,"securities":securities,"categories":categories,"shares":shares,
            "deferred_revenue_maturity_pct":maturity}


def annual_checks(checks: Checks, symbol: str, snapshot: dict, pdf: dict, filing: dict | None) -> list[dict]:
    """Reconcile reported balances, print rounding, sources and fiscal-history completeness."""
    from finding_alphas.market_data.reconciliation import near
    from finding_alphas.reporting.dossier import million

    page_map = {8:("revenue","ebit","net_income"), 9:("assets","liabilities","equity","common_equity"),
                10:("cfo","capex","depreciation"), 11:("debt","cash","current_assets","current_liabilities")}
    data_rows = []
    reported = snapshot["annual"]
    assert len({row["period_end"] for row in reported}) == len(reported)
    for index, year in enumerate(reported):
        observed = year["observations"]
        values = year["values"]
        for page, keys in page_map.items():
            section = pdf["pages"][page-1]["text"].splitlines()
            row_start = section.index(year["period_end"]) if year["period_end"] in section and index < 8 else None
            for column, key in enumerate(keys, 1):
                val = values.get(key)
                obs = observed.get(key) or {}
                printed = section[row_start+column] if row_start is not None else None
                if printed is not None:
                    expected = million(val)
                    checks.add(symbol,f"p. {page} · {year['period_end']}",key,printed,(expected,expected,expected),
                               displayed=printed,unit="M "+year["currency"])
                data_rows.append(dict(symbol=symbol, date=year["period_end"], metric=key, value=val,
                    unit=year["currency"], source=obs.get("source"), published_on=obs.get("published_on"),
                    tag=obs.get("tag"), source_period=obs.get("period_end"), accession=obs.get("accession"),
                    classification="observado" if obs else "derivado" if val is not None else "ausente",
                    formula=year["derivations"].get(key), zero_flag=val == 0, original_pdf_page=page if printed is not None else None,
                    original_pdf_cell=printed, original_pdf_column=column+1 if printed is not None else None))
        visible = set().union(*page_map.values())
        for key in sorted(values.keys()-visible):
            obs = observed.get(key) or {}
            data_rows.append(dict(symbol=symbol,date=year["period_end"],metric=key,value=values[key],
                unit=obs.get("currency",year["currency"]), source=obs.get("source"), published_on=obs.get("published_on"),
                tag=obs.get("tag"),source_period=obs.get("period_end"),accession=obs.get("accession"),
                classification="observado" if obs else "derivado",formula=year["derivations"].get(key),
                zero_flag=values[key] == 0, original_pdf_page=None))
        required = ("assets", "liabilities", "equity")
        if all(key in values for key in required):
            a, l, e = (values[key] for key in required)
            scale = max(1, abs(a), abs(l+e))
            close = (near(a,l+e,.001), abs(Decimal(str(a))-Decimal(str(l))-Decimal(str(e))) <= Decimal(str(scale)) / 1000,
                     abs(fsum([a,-l,-e])) <= scale*.001)
            checks.add(symbol,f"p. 9 / snapshot · {year['period_end']}","control balance",year["balance"],
                       tuple("PASS" if p else "CONFLICT" for p in close),unit="estado")
        if filing:
            for key, series in filing["values"].items():
                if index < len(series) and key in values:
                    val = values[key]
                    expected = series[index]*MILLION
                    checks.add(symbol,f"10-K y snapshot · {year['period_end']}",key,expected,
                               (val,float(Decimal(str(val))),int(val)),unit=year["currency"])
    return data_rows


def valuation_checks(checks: Checks, symbol: str, snapshot: dict) -> DCF:
    """Triple-check each scenario, projection and applicable sensitivity cell."""
    from dataclasses import replace

    value = snapshot["valuation"]
    a = value["assumptions"]
    series = snapshot["annual"]
    year, prior = (row["values"] for row in series[:2])
    model = DCF(year["revenue"], a["growth"], a["operating_margin"],a["tax_rate"],a["net_reinvestment_ratio"],
                a["discount_rate"],a["terminal_growth"],a["years"],a["net_debt"],a["shares"])
    shares = model.shares
    sign = (year["debt"], -year["cash"])
    checks.add(symbol,"pp. 11 y 16","deuda neta",model.net_debt,(sum(sign),fsum(sign),sum(map(Decimal,sign))))
    if a["working_capital_basis"] == "OBSERVED":
        keys = ("current_assets","cash","current_liabilities","current_debt_total")
        signs = (1,-1,-1,1)
        first, second = [tuple(row[k]*s for k,s in zip(keys,signs)) for row in (year,prior)]
        delta = tuple(x-y for x,y in zip(first,second))
        checks.add(symbol,"p. 14","variación circulante",a["working_capital_change"],
                   (sum(first)-sum(second),fsum(delta),sum(map(Decimal,delta))))
    for name, scenario in value["scenarios"].items():
        clone = replace(model,growth=scenario["growth"],margin=scenario["margin"],rate=scenario["discount_rate"])
        pv, terminal, ev = clone.present_value()
        decimal_pv, decimal_term, decimal_ev = clone.via_decimal()
        series_ev = clone.via_series()
        rate = (1+clone.growth)/(1+clone.rate)
        closed_terminal = clone.revenue * (clone.margin*(1-clone.tax)-clone.reinvestment) * rate**clone.years
        closed_terminal *= (1+clone.terminal_growth)/(clone.rate-clone.terminal_growth)
        for key, result in (
            ("ev",(ev,float(decimal_ev),series_ev)), ("terminal_pv",(terminal,float(decimal_term),closed_terminal)),
            ("equity",(ev-model.net_debt,float(decimal_ev)-model.net_debt,series_ev-model.net_debt)),
            ("price",((ev-model.net_debt)/shares,float(decimal_ev-Decimal(model.net_debt))/shares,clone.price())),
            ("terminal_share",(terminal/ev,float(decimal_term/decimal_ev),closed_terminal/series_ev))):
            checks.add(symbol,f"p. 16 · {name}",key,scenario[key],result,tolerance=1e-6)
        if name == "BASE":
            for index, row in enumerate(value["projections"]):
                step = index+1
                revenues = (model.revenue*(1+model.growth)**step,
                            float(Decimal(model.revenue)*(1+Decimal(str(model.growth)))**step),
                            model.revenue*np.prod(np.full(step,1+model.growth)))
                margin = model.margin*(1-model.tax)-model.reinvestment
                flows = (revenues[0]*margin, float(decimal_pv[index])*(1+model.rate)**step,
                         (revenues[2]*model.margin*(1-model.tax))-revenues[2]*model.reinvestment)
                for key, inputs in (("revenue",revenues),("fcff",flows),
                                    ("present_value",(pv[index],float(decimal_pv[index]),flows[2]/(1+model.rate)**step))):
                    checks.add(symbol,f"p. 15 · año {step}",key,row[key],inputs,tolerance=1e-6)
    for row in value["sensitivity"]:
        clone = replace(model,rate=row["discount_rate"],terminal_growth=row["terminal_growth"])
        if row["price"] is not None:
            results = (clone.present_value()[2],float(clone.via_decimal()[2]),clone.via_series())
            checks.add(symbol,f"p. 16 · r={clone.rate:.3f}, g={clone.terminal_growth:.3f}","sensibilidad",
                       row["price"],tuple((ev-model.net_debt)/shares for ev in results),tolerance=1e-7)
    return model


def legacy_risk(values: NDArray[np.float64]) -> dict:
    """Reproduce legacy published risk using its linear quantile and inclusive tail."""
    equity = np.r_[1, np.cumprod(1+values)]
    cutoff = np.quantile(values,.05)
    sd = np.std(values,ddof=1)
    return {"observations":len(values),"annualized_volatility":float(sd*np.sqrt(252)),
            "annualized_return":float(equity[-1]**(252/len(values))-1),
            "sharpe_zero":float(values.mean()*np.sqrt(252)/sd),
            "max_drawdown":float(np.min(equity/np.maximum.accumulate(equity)-1)),
            "var":float(max(0,-cutoff)),"expected_shortfall":float(max(0,-values[values<=cutoff].mean()))}


def descriptive(values: pd.Series) -> dict:
    """Describe a nonempty sample with ddof=1 and explicitly handle an untied mode."""
    p = values.quantile(np.array(PERCENTILES)/100)
    frequencies = values.value_counts()
    named = values.mean()
    sd = values.std(ddof=1)
    iqr = p[.75]-p[.25]
    return {"n":len(values),"mean":named,"median":values.median(),
            "modes":frequencies[frequencies == frequencies.max()].index.tolist() if frequencies.max()>1 else [],
            "var":values.var(ddof=1),"sd":sd,"iqr":iqr,"cv":sd/named if named else None,
            "skew":stats.skew(values,bias=False),"excess_kurtosis":stats.kurtosis(values,bias=False),
            "percentiles":dict(zip(map(str,PERCENTILES),p)),"outliers_3sd":values.index[(values-named).abs()>3*sd].tolist(),
            "outliers_iqr":values.index[(values<p[.25]-1.5*iqr)|(values>p[.75]+1.5*iqr)].tolist()}


def interval(draws: NDArray[np.float64]) -> dict:
    """Extract central percentile intervals at the required levels."""
    return {str(int(round(level*100))):np.quantile(draws,[(1-level)/2,(1+level)/2]).tolist() for level in LEVELS}


def resample_block(data: NDArray[np.float64], statistic: Callable[[np.ndarray], np.ndarray]) -> dict:
    """Deterministic circular block bootstrap with matched cross-sectional observations."""
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0,len(data),size=(BOOTSTRAPS,(len(data)+BLOCK-1)//BLOCK))
    indices = ((starts[:,:,None]+np.arange(BLOCK))%len(data)).reshape(BOOTSTRAPS,-1)[:,:len(data)]
    return interval(statistic(data[indices]))


def hypothesis_tests(returns: pd.DataFrame) -> dict:
    """Return exploratory temporal tests with practical magnitude estimates and Holm correction."""
    active = (returns["AAPL"]-returns["SPY"]).to_numpy()
    first, second = np.array_split(active,2)
    thirds = np.array_split(active,3)
    welch = stats.ttest_ind(first,second,equal_var=False)
    mann = stats.mannwhitneyu(first,second,alternative="two-sided")
    anova = stats.f_oneway(*thirds)
    table = np.array([[(x<0).sum(),(x>=0).sum()] for x in (first,second)])
    chi = stats.chi2_contingency(table,correction=False)
    pooled = np.sqrt(((len(first)-1)*first.var(ddof=1)+(len(second)-1)*second.var(ddof=1))/(len(active)-2))
    grand = active.mean()
    eta2 = sum(len(values)*(values.mean()-grand)**2 for values in thirds)/((active-grand)**2).sum()
    raw = np.array([welch.pvalue,mann.pvalue,anova.pvalue,chi.pvalue])
    return {"tests":[dict(name=name,statistic=float(s),p=float(p),p_holm=float(h),effect=float(effect),effect_name=label)
                     for name,s,p,h,effect,label in zip(("Welch","Mann–Whitney","ANOVA","Chi-cuadrado"),
                        (welch.statistic,mann.statistic,anova.statistic,chi.statistic),raw,
                        sm.stats.multipletests(raw,method="holm")[1],
                        ((first.mean()-second.mean())/pooled,2*mann.statistic/(len(first)*len(second))-1,
                         eta2,np.sqrt(chi.statistic/len(active))),
                        ("d de Cohen","correlación biserial de rango","η²","V de Cramér"))],
            "active_mean_difference_bp":float((first.mean()-second.mean())*10_000), "counts":table.tolist(),
            "active_mean_ci":resample_block(active,lambda x:x.mean(axis=1))}


def distribution_fits(data: NDArray[np.float64]) -> list[dict]:
    """Compare same-support AICs and bootstrap composite-null KS diagnostics."""
    rows = []
    losses = -data
    threshold = float(np.quantile(losses,.9))
    for name, distribution, sample, known in (
        ("Normal",stats.norm,data,{}), ("Student-t",stats.t,data,{}),
        ("Lognormal del factor bruto",stats.lognorm,1+data,{"loc":0}),
        ("Pareto sobre cola inferior del retorno",stats.pareto,losses[losses>=threshold],{"loc":0,"scale":threshold}),
    ):
        fixed = {"f"+key:value for key,value in known.items()}
        fitted = distribution.fit(sample,**fixed)
        result = stats.goodness_of_fit(distribution,sample,known_params=known,statistic="ks",
                                       n_mc_samples=FIT_BOOTSTRAPS,rng=np.random.default_rng(SEED))
        rows.append(dict(name=name,n=len(sample),parameters=list(fitted),ks=float(result.statistic),
                         p=float(result.pvalue),aic=float(2*(len(fitted)-len(known))-2*distribution.logpdf(sample,*fitted).sum()),
                         scope="cola" if distribution == stats.pareto else "serie completa"))
    return rows


def pairs_and_models(returns: pd.DataFrame) -> dict:
    """Fit benchmark diagnostics, PCA, Markov regimes and chronological forecasts."""
    columns = ["AAPL","SPY","MSFT"]
    values = returns[columns]
    y = values["AAPL"]
    x = sm.add_constant(values[["SPY","MSFT"]])
    ols = sm.OLS(y,x).fit()
    robust = ols.get_robustcov_results(cov_type="HAC",maxlags=BLOCK)
    covariance = values.cov()*252
    standardized = (values-values.mean())/values.std(ddof=1)
    _, singular, loading = np.linalg.svd(standardized, full_matrices=False)
    state = (y.to_numpy()<0).astype(int)
    transitions = np.zeros((2,2),dtype=int)
    np.add.at(transitions,(state[:-1],state[1:]),1)
    transition = transitions/transitions.sum(axis=1,keepdims=True)
    stationary = np.linalg.lstsq(np.r_[transition.T-np.eye(2),[[1,1]]],np.array([0,0,1]),rcond=None)[0]
    posterior = stats.beta(1+state.sum(),1+len(state)-state.sum())
    train, holdout = y.iloc[:-FORECAST_HOLDOUT].to_numpy(), y.iloc[-FORECAST_HOLDOUT:].to_numpy()
    seasonality = STL(train,period=5,robust=True).fit()
    predictions = {}
    for name, seasonal in (("ARIMA",(0,0,0,0)),("SARIMA",(1,0,0,5))):
        fitted = ARIMA(train,order=(1,0,1),seasonal_order=seasonal).fit()
        forecast = fitted.get_forecast(steps=len(holdout))
        predictions[name] = {"mean":forecast.predicted_mean.tolist(),"rmse":float(np.sqrt(np.mean((holdout-forecast.predicted_mean)**2))),
                             "aic":float(fitted.aic),"intervals":{str(round(100*l)):forecast.conf_int(alpha=1-l).tolist() for l in LEVELS},
                             "converged":bool(fitted.mle_retvals.get("converged",False))}
    return {"correlations":{name:values.corr(method=name).to_dict() for name in ("pearson","spearman","kendall")},
        "covariance_annualized":covariance.to_dict(),"pca":{"variables":columns,"loading":loading.tolist(),
        "explained":(singular**2/np.sum(singular**2)).tolist()},
        "regression":{"coefficients":ols.params.to_dict(),"r2":ols.rsquared,"r2_adj":ols.rsquared_adj,"f":ols.fvalue,
                      "f_p":ols.f_pvalue,"p_classical":ols.pvalues.to_dict(),"p_hac":dict(zip(x.columns,robust.pvalues)),
                      "ci_hac":{str(round(level*100)):dict(zip(x.columns,robust.conf_int(alpha=1-level).tolist())) for level in LEVELS},
                      "bp_p":het_breuschpagan(ols.resid,x)[1],"dw":durbin_watson(ols.resid),
                      "vif":{key:variance_inflation_factor(x.to_numpy(),i) for i,key in enumerate(x.columns) if i},
                      "cusum_p":breaks_cusumolsresid(ols.resid,ddof=x.shape[1])[1]},
        "markov":{"counts":transitions.tolist(),"transition":transition.tolist(),"stationary":stationary.tolist()},
        "bayes":{"posterior_a":1+int(state.sum()),"posterior_b":1+len(state)-int(state.sum()),
                 "loss_probability":float(posterior.mean()),"credible_interval":{str(round(l*100)):posterior.interval(l) for l in LEVELS}},
        "forecast":{"holdout":len(holdout),"zero_rmse":float(np.sqrt(np.mean(holdout**2))),"models":predictions,
                    "stl":{"trend":seasonality.trend.tolist(),"seasonal":seasonality.seasonal.tolist(),"residual":seasonality.resid.tolist()}},
        "residuals":ols.resid.tolist()}


def portfolio_experiment(close: pd.DataFrame, returns: pd.DataFrame) -> dict:
    """Run a frozen three-instrument replay and exercise the existing constrained optimizer."""
    close = close.loc[:,["AAPL","MSFT","SPY"]].dropna()
    p = {key:{day.date():v for day,v in close[key].items()} for key in close}
    prefix = {key:dict(list(values.items())[:220]) for key,values in p.items()}
    run = replay(p,20,1,5)
    truncated = replay(prefix,20,1,5)
    assert run["curve"][:len(truncated["curve"])] == truncated["curve"]
    pesos = [1/3]*3
    aggregation = matrix(p,pesos)
    features = returns[["AAPL","MSFT"]]
    candidates = [Candidate(symbol,"USA","VALUE",0,.014,float(252*features[symbol].mean())) for symbol in features]
    constrained = allocate(candidates,features.to_numpy())
    return {"replay":run,"portfolio":aggregation,"optimizer":constrained,"replay_prefix_checks":len(truncated["curve"])}


def financial_extensions(model: DCF, snapshot: dict, filing: dict, cpi: dict) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    """Audit economic assumptions and enrich the fiscal analysis from primary data."""
    from dataclasses import replace

    fiscal = pd.DataFrame.from_dict({year["period_end"]:year["values"] for year in snapshot["annual"]},orient="index").sort_index()
    fiscal.index = pd.DatetimeIndex(fiscal.index)
    series = fiscal["revenue"].dropna()
    consecutive = series.index.to_series().diff().dt.days.between(330,400)
    fiscal["revenue_yoy"] = series.pct_change(fill_method=None).where(consecutive)
    fiscal["revenue_base_100"] = 100*series/series.iloc[0]
    fiscal["cpi_september"] = fiscal.index.year.map({int(key):value for key,value in cpi.items()})
    fiscal["revenue_real_2026_usd"] = series*cpi["2026"]/fiscal["cpi_september"].where(fiscal.index.month == 9)
    fiscal["fcf_after_capex"] = fiscal["cfo"]-fiscal["capex"]
    fiscal["cash_conversion_5y"] = fiscal["fcf_after_capex"].rolling(5).sum()/fiscal["net_income"].rolling(5).sum()
    capital = fiscal["equity"]+fiscal["debt"]-fiscal["cash"]
    nopat = fiscal["ebit"]*(1-fiscal["tax"]/fiscal["pretax_income"])
    capital_growth = float(capital.iloc[-1]-capital.iloc[-6])
    nopat_growth = float(nopat.iloc[-1]-nopat.iloc[-6])
    score_change = nopat_growth/(capital_growth+float(capital.iloc[-6])*.01)
    contiguous = fiscal["revenue"].iloc[-8:]
    yearly = contiguous.pct_change(fill_method=None).dropna().to_numpy()
    cagr = float(stats.gmean(1+yearly)-1)
    assert np.isclose(cagr,(contiguous.iloc[-1]/contiguous.iloc[0])**(1/len(yearly))-1)
    real = fiscal["revenue_real_2026_usd"].iloc[-8:]
    real_cagr = (real.iloc[-1]/real.iloc[0])**(1/(len(real)-1))-1
    market_price = float(snapshot["quote"]["price"])
    implied_ev = model.shares*market_price+model.net_debt
    scenarios = snapshot["valuation"]["scenarios"]
    segments = pd.DataFrame(filing["categories"], index=[2026,2025,2024]).T
    primary = filing["values"]
    assert np.array_equal(segments.sum(axis=0).to_numpy(),primary["revenue"])
    assert all(s-c == g and g-o == e and e+i == p and p-t == n for s,c,g,o,e,i,p,t,n in zip(
        *(primary[name] for name in ("revenue","cost_sales","gross_profit","opex","ebit","other_income","pretax_income","tax","net_income"))))
    share = segments[2026]/segments[2026].sum()
    increment = segments[2026]-segments[2025]
    s = segments.assign(share_2026=share,increment_2026=increment,share_of_increment=increment/increment.sum())
    s = s.sort_values("share_2026",ascending=False)
    s["cumulative_share_2026"] = s["share_2026"].cumsum()
    current_securities, noncurrent_securities = filing["securities"]
    excess = (current_securities[0]+noncurrent_securities[0])*MILLION
    delta_curr_securities = (current_securities[0]-current_securities[1])*MILLION
    bridge = model.net_debt-excess
    corrected = replace(model,reinvestment=model.reinvestment-delta_curr_securities/model.revenue,net_debt=bridge)
    assert corrected.rate > corrected.terminal_growth
    stated_valuation = model.price()
    # Terminal recoveries, implied IRR and payback use the market enterprise outlay.
    explicit, terminal, _ = model.present_value()
    undisc = explicit*(1+model.rate)**np.arange(1,model.years+1)
    total = undisc.copy()
    total[-1] += terminal*(1+model.rate)**model.years
    disc = explicit.copy()
    disc[-1] += terminal
    def payback(cash_flows: np.ndarray) -> int | None:
        """Return the first full year meeting outlay for year-end receipts."""
        paid = np.flatnonzero(np.cumsum(cash_flows)>=implied_ev)
        return int(paid[0]+1) if paid.size else None
    def npv(rate: float) -> float:
        """Value market outlay and terminal-inclusive annual flows at an independent IRR trial rate."""
        return float(np.polynomial.polynomial.polyval(1/(1+rate),np.r_[-implied_ev,total]))
    size = .00001
    fields = ("rate","terminal_growth","growth","margin","reinvestment","tax")
    sensitivity = {key:(replace(model,**{key:getattr(model,key)+size}).price()-
                        replace(model,**{key:getattr(model,key)-size}).price())/(2*size)*.01 for key in fields}
    base_spread = model.rate-model.terminal_growth
    assert np.isclose(sensitivity["margin"], (
        replace(model,margin=1,tax=0,reinvestment=0).via_series()*(1-model.tax)/model.shares*.01))
    implied_growth = optimize.brentq(lambda g:replace(model,growth=g).price()-market_price,-.5,.8)
    implied_rate = optimize.brentq(lambda rate:replace(model,rate=rate).price()-market_price,model.terminal_growth+.01,.5)
    average = float(np.mean([scenarios[name]["price"] for name in ("BAJISTA","BASE","ALCISTA")]))
    revenue = primary["revenue"][0]
    gross_margin = primary["gross_profit"][0]/revenue
    margins = {"gross":gross_margin,"operating":primary["ebit"][0]/revenue,"net":primary["net_income"][0]/revenue}
    doc_metrics = snapshot["metrics"]
    score = snapshot["valuation"]["scenarios"]["BASE"]
    assert model.shares == filing["shares"]
    return {"reported_price":market_price,"base_price":stated_valuation,"base_gap":stated_valuation/market_price-1,
            "revenue_m":revenue,"gross_profit_m":primary["gross_profit"][0],"cfo_m":primary["cfo"][0],
            "capex_m":primary["capex"][0],"fcf_m":primary["cfo"][0]-primary["capex"][0],
            "current_securities_m":current_securities[0],"noncurrent_securities_m":noncurrent_securities[0],
            "scenario_prices":{key:scenario["price"] for key,scenario in scenarios.items()},"terminal_pv":score["terminal_pv"],
            "iphone_share":share.loc["iPhone"],"iphone_services_share":share.loc[["iPhone","Services (1)"]].sum(),
            "iphone_services_increment":s.loc[["iPhone","Services (1)"],"share_of_increment"].sum(),
            "first_period_for_cagr":contiguous.index[0], "last_period_for_cagr":contiguous.index[-1],
            "cagr_nominal":cagr,"cagr_real":real_cagr,"revenue_yoy_nominal":fiscal["revenue_yoy"].iloc[-1],
            "revenue_yoy_real":real.iloc[-1]/real.iloc[-2]-1,"margins":margins,"product_hhi":float(share.dot(share)),
            "segments_to_80pct":int((s["cumulative_share_2026"]<.8).sum()+1),"securities":excess,
            "securities_change":delta_curr_securities,"bridge_adjusted":bridge,"nwc_adjusted":snapshot["valuation"]["assumptions"]["working_capital_change"]-delta_curr_securities,
            "value_bridge_only":replace(model,net_debt=bridge).price(),"value_bridge_nwc":corrected.price(),
            "terminal_share":scenarios["BASE"]["terminal_share"],"terminal_spread":base_spread,
            "net_debt":model.net_debt,"annual_window":len(series),"implied_growth":implied_growth,"implied_rate":implied_rate,
            "sensitivities":dict(sorted(sensitivity.items(), key=lambda item:-abs(item[1]))),
            "threshold_market_price_for_30pct_margin":stated_valuation*(1-.30),"conditional_ev_equal_weights":average,
            "market_ev":implied_ev,"npv_at_market":npv(model.rate),"irr_at_market":optimize.brentq(npv,-.80,.80),
            "payback_explicit":payback(undisc),"payback_with_terminal":payback(total),
            "discounted_payback":payback(disc),"roe":doc_metrics["roe"],"roic":doc_metrics["roic"],
            "roiic_5y":nopat_growth/capital_growth,"roiic_delta_capital":capital_growth,"roiic_delta_nopat":nopat_growth,
            "roiic_if_capital_1pct_higher":score_change,"cash_conversion_5y":fiscal["cash_conversion_5y"].iloc[-1],
            "payback_max_year":model.years,"gross_cost_elasticity_discrete":
                (primary["cost_sales"][0]/primary["cost_sales"][1]-1)/(primary["revenue"][0]/primary["revenue"][1]-1),
            "share_based_compensation_ratio":primary["sbc"][0]/revenue}, fiscal, s
