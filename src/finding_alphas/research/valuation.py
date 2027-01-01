from dataclasses import asdict, dataclass
from datetime import date
from math import isfinite
from statistics import median

import numpy as np

MIN_SIMULATIONS = 10_000
MAX_SIMULATIONS = 50_000
LEGACY_MIN_SIMULATIONS = 128
MIN_TERMINAL_SPREAD = .01
DCF_SHOCK_SD = (.035, .025, .014, .007)
DCF_PERCENTILES = (.005, .01, .025, .05, .10, .25, .50, .75, .90, .95, .975, .99, .995)


@dataclass(frozen=True)
class ModelInputs:
    discount_rate: float = .095
    terminal_growth: float = .025
    years: int = 7
    simulations: int = MIN_SIMULATIONS
    seed: int = 42
    discount_mode: str = "SCENARIO"
    equity_risk_premium: float = .05
    country_risk_premium: float = 0

    def validate(self, *, financial=False) -> None:
        """Validate the DCF domain, including the legacy request range."""
        if not .02 <= self.discount_rate <= .50:
            raise ValueError("La tasa de descuento debe estar entre 2% y 50%.")
        if (not -.05 <= self.terminal_growth <= .06
                or (not financial and self.discount_rate < self.terminal_growth + MIN_TERMINAL_SPREAD)):
            raise ValueError("La tasa de descuento debe superar el crecimiento terminal en al menos 1 punto.")
        if (not isinstance(self.years, int) or not isinstance(self.simulations, int)
                or not 3 <= self.years <= 15 or not LEGACY_MIN_SIMULATIONS <= self.simulations <= MAX_SIMULATIONS):
            raise ValueError("Horizonte o simulaciones fuera de rango.")
        if not isinstance(self.seed, int) or self.seed < 0:
            raise ValueError("La semilla debe ser un entero no negativo.")
        if self.discount_mode not in {"SCENARIO","AUTO"}:
            raise ValueError("Modo de descuento desconocido.")
        if not .01<=self.equity_risk_premium<=.15 or not 0<=self.country_risk_premium<=.15:
            raise ValueError("Prima de riesgo fuera de dominio.")

    @property
    def simulation_draws(self) -> int:
        """Upgrade old requests to the current Monte Carlo sample floor."""
        return max(self.simulations, MIN_SIMULATIONS)


def ratio(numerator, denominator):
    if (numerator is None or denominator is None or denominator <= 0
            or not isfinite(numerator) or not isfinite(denominator)):
        return None
    return numerator/denominator


def adjacent(a, b, years=1):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days - 365.2425*years) <= 35


def invested(values):
    if not {"equity", "debt", "cash"} <= values.keys():
        return None
    return values["equity"] + values["debt"] - values["cash"] - values.get("short_term_investments",0)


def nopat(values):
    tax = ratio(values.get("tax"), values.get("pretax_income"))
    if values.get("ebit") is None or tax is None or not 0 <= tax <= .55:
        return None
    return values["ebit"]*(1-tax)


def analytics(years, market_cap=None):
    if not years:
        return {}
    annual = years[0]["values"]
    old = next((y["values"] for y in years[1:] if adjacent(years[0]["period_end"], y["period_end"])), {})
    capital = invested(annual)
    old_capital = invested(old)
    taxable_nopat = nopat(annual)
    fcf = annual["cfo"] - annual["capex"] if {"cfo","capex"} <= annual.keys() else None
    consecutive = [years[0]]
    for year in years[1:]:
        if not adjacent(consecutive[-1]["period_end"], year["period_end"]):
            break
        consecutive.append(year)
    roiic = {}
    for count in (3, 5):
        previous = consecutive[count]["values"] if len(consecutive) > count else {}
        previous_capital, previous_profit = invested(previous), nopat(previous)
        roiic[f"roiic_{count}y"] = (ratio(taxable_nopat-previous_profit, capital-previous_capital)
                                  if None not in (taxable_nopat, previous_profit, capital, previous_capital)
                                  and capital-previous_capital > max(abs(previous_capital)*.01, 1) else None)
    for tenure in range(len(consecutive)-1,0,-1):
        previous = consecutive[tenure]["values"]
        prior_capital,prior_profit = invested(previous),nopat(previous)
        if (None not in (capital,prior_capital,taxable_nopat,prior_profit)
                and capital-prior_capital>max(abs(prior_capital)*.01,1)):
            roiic.update(roiic_longest=(taxable_nopat-prior_profit)/(capital-prior_capital),roiic_years=tenure)
            break
    five = [row["values"] for row in consecutive[:5]]
    conversion = None
    if len(five) == 5 and all({"cfo","capex","net_income"} <= v.keys() for v in five):
        conversion = ratio(sum(v["cfo"]-v["capex"] for v in five), sum(v["net_income"] for v in five))
    earnings_yield = ratio(annual.get("net_income"), market_cap)
    debt = annual.get("debt")
    cash = annual.get("cash")
    return dict(
        gross_margin=ratio(annual.get("gross_profit"),annual.get("revenue")),
        research_intensity=ratio(annual.get("research_development"),annual.get("revenue")),
        stock_compensation_to_sales=ratio(annual.get("stock_compensation"),annual.get("revenue")),
        interest_coverage=ratio(annual.get("ebit"),annual.get("interest_expense")),
        revenue=annual.get("revenue"), cfo=annual.get("cfo"), free_cash_flow=fcf, net_income=annual.get("net_income"),
        operating_margin=ratio(annual.get("ebit"), annual.get("revenue")),
        net_margin=ratio(annual.get("net_income"), annual.get("revenue")),
        cfo_margin=ratio(annual.get("cfo"), annual.get("revenue")),
        fcf_margin=ratio(fcf, annual.get("revenue")),
        fcf_conversion=conversion,
        current_ratio=ratio(annual.get("current_assets"), annual.get("current_liabilities")),
        cash_only_ratio=ratio(cash, annual.get("current_liabilities")),
        cfo_to_current_liabilities=ratio(annual.get("cfo"), annual.get("current_liabilities")),
        capex_to_sales=ratio(annual.get("capex"), annual.get("revenue")),
        debt_to_assets=ratio(debt, annual.get("assets")),
        debt_to_equity=ratio(debt, annual.get("common_equity")),
        net_debt_to_ebitda=ratio(debt-cash-annual.get("short_term_investments",0), annual["ebit"]+annual["depreciation"])
        if None not in (debt,cash) and {"ebit","depreciation"} <= annual.keys() else None,
        roe=ratio(annual.get("net_income"), annual.get("common_equity")),
        roic=ratio(taxable_nopat, (capital+old_capital)/2) if None not in (capital,old_capital) else None,
        revenue_growth=(annual["revenue"]/old["revenue"]-1) if annual.get("revenue") is not None
        and old.get("revenue", 0) > 0 else None,
        price_earnings=1/earnings_yield if earnings_yield and earnings_yield > 0 else None,
        price_book=ratio(market_cap, annual.get("common_equity")),
        **roiic,
    )


def _terminal_reinvestment(reinvestment, growth, margin, tax, roic):
    if roic is None:
        raise ValueError("El crecimiento requiere un retorno de capital explícito.")
    return np.maximum(reinvestment,np.maximum(growth,0)*np.maximum(margin*(1-tax),0)/roic)


def _planned_reinvestment(step, growth, margin, tax, roic):
    floor = step["investment_floor"]
    if step["budget_growth"] is None:
        return _terminal_reinvestment(floor,growth,margin,tax,roic)
    return floor+_terminal_reinvestment(0,growth-step["budget_growth"],margin,tax,roic)


def operating_capital_basis(years):
    """Use one consistent definition for the latest two or three fiscal years."""
    for basis, keys in (
        ("NONCASH", ("current_assets", "cash", "current_liabilities", "current_debt_total")),
        ("TRADE_PROXY", ("accounts_receivable", "inventory", "accounts_payable")),
    ):
        ratios = []
        for year in years[:3]:
            row = year["values"]
            if not all(row.get(k) is not None for k in keys) or (row.get("revenue") or 0) <= 0:
                break
            capital = (row["accounts_receivable"] + row["inventory"] - row["accounts_payable"]
                       if basis == "TRADE_PROXY" else _noncash_capital(row))
            ratios.append(capital / row["revenue"])
        if len(ratios) >= 2:
            return dict(basis=basis, observations=ratios, ratio=median(ratios))
    return dict(basis="INSUFFICIENT", observations=[], ratio=None)


def _forecast_plan(consensus, annual, horizon, growth, margin, terminal_growth, terminal_margin,
                   investment, working_capital, capital_ratio=None):
    """Offsets preserve the same forecast in scenarios, inverse DCF and simulation."""
    plan = []
    prior_revenue = annual["revenue"]
    explicit = consensus[:horizon-1]  # Reserve a year for the mature business.
    for i in range(horizon):
        fade = i/(horizon-1)
        base_growth = growth+(terminal_growth-growth)*fade
        base_margin = margin+(terminal_margin-margin)*fade
        dg = dm = 0.
        budget_growth = None
        floor = investment*(1-fade)
        if i < len(explicit):
            point = explicit[i]
            sales = point["revenue"]["value"]
            dg = sales/prior_revenue-1-base_growth
            dm = point["ebit"]["value"]/sales-base_margin
            if "capital_expenditures" in point:
                # D&A and the working capital investment are scaled to sales.
                floor = max(0., point["capital_expenditures"]["value"]/sales
                            + ((working_capital or 0)-annual["depreciation"])/annual["revenue"])
                if capital_ratio is not None:
                    # Incremental operating capital follows the change in sales, not total sales.
                    # Do not fund growth with assumed asset liquidation or supplier credit.
                    net_capex = max(0., point["capital_expenditures"]["value"]/sales
                                    - annual["depreciation"]/annual["revenue"])
                    floor = net_capex + max(0., capital_ratio*(sales-prior_revenue)/sales)
                    budget_growth = sales/prior_revenue-1
                elif working_capital is not None:
                    budget_growth = sales/prior_revenue-1
            prior_revenue = sales
        elif explicit:
            # Resume normalised sales growth and fade the last forecast margin.
            last = explicit[-1]
            last_margin = last["ebit"]["value"]/last["revenue"]["value"]
            remaining = (horizon-1-i)/(horizon-len(explicit))
            dm = terminal_margin+(last_margin-terminal_margin)*remaining-base_margin
        plan.append(dict(growth_adjustment=dg, margin_adjustment=dm, investment_floor=floor,
                         budget_growth=budget_growth))
    return plan


def _dcf(revenue, growth, margin, tax, reinvestment, rate, terminal_growth, terminal_margin, roic, years, plan=None):
    roic = rate if roic is None else roic  # Missing evidence assumes zero excess return, never free growth.
    values = []
    for year in range(1, years+1):
        fade = (year-1)/(years-1)
        year_growth = growth+(terminal_growth-growth)*fade
        year_margin = margin+(terminal_margin-margin)*fade
        if plan:
            step = plan[year-1]
            year_growth += step["growth_adjustment"]
            year_margin += step["margin_adjustment"]
            required_investment = _planned_reinvestment(step,year_growth,year_margin,tax,roic)
        else:
            required_investment = _terminal_reinvestment(reinvestment,year_growth,year_margin,tax,roic)
        revenue *= 1+year_growth
        fcff = revenue*(year_margin*(1-tax)-required_investment)
        values.append(dict(year=year,revenue=revenue,fcff=fcff,present_value=fcff/(1+rate)**year,
                           growth=year_growth,operating_margin=year_margin,reinvestment_ratio=float(required_investment)))
    terminal_investment = _terminal_reinvestment(0 if plan else reinvestment,terminal_growth,terminal_margin,tax,roic)
    terminal_fcff = revenue*(1+terminal_growth)*(terminal_margin*(1-tax)-terminal_investment)
    terminal = terminal_fcff/(rate-terminal_growth)/(1+rate)**years
    return values,terminal,sum(row["present_value"] for row in values)+terminal


def _noncash_capital(row):
    return (row["current_assets"]-row["cash"]-row.get("short_term_investments",0)
            -row["current_liabilities"]+row["current_debt_total"])


def _net_reinvestment(annual, previous):
    nwc = {"current_assets","cash","current_liabilities","current_debt_total"}
    if not nwc <= annual.keys() or not nwc <= previous.keys():
        return None
    return _noncash_capital(annual)-_noncash_capital(previous)


def simulation_summary(simulated, price, draws, *, definition):
    simulated = np.asarray(simulated,dtype=float)
    simulated = simulated[np.isfinite(simulated)]
    if not len(simulated):
        return None
    quantiles = dict(zip(DCF_PERCENTILES,np.quantile(simulated,DCF_PERCENTILES).tolist()))
    p10,p50,p90 = (quantiles[p] for p in (.10,.50,.90))
    midpoints = [float(np.median(chunk)) for chunk in np.array_split(simulated,4) if len(chunk)]
    denominator = max(abs(p50),price)
    numerical = (max(midpoints)-min(midpoints))/denominator
    lower,upper = quantiles[.01],quantiles[.99]
    if lower==upper:
        lower,upper = lower-.5,upper+.5
    counts,edges = np.histogram(simulated,bins=12,range=(lower,upper))
    return dict(p10=p10,p50=p50,p90=p90,accepted=len(simulated),draws=draws,rejected=1-len(simulated)/draws,
                central_intervals={str(level):[quantiles[left],quantiles[right]] for level,left,right in
                                   [(90,.05,.95),(95,.025,.975),(99,.005,.995)]},
                simulated_mean=float(np.mean(simulated)),below_market=float(np.mean(simulated<price)),
                relative_interval_width=(p90-p10)/denominator,
                numerical_median_dispersion=numerical,median_dispersion=numerical,
                numerical_definition="Variación entre medianas de cuatro lotes; no riesgo económico",
                central_histogram=[dict(left=float(a),right=float(b),midpoint=float((a+b)/2),count=int(n))
                                   for a,b,n in zip(edges,edges[1:],counts)],definition=definition)


def _residual(annual, shares, price, params, assumptions, trace=None, consensus=None):
    book, income, dividend = (annual.get(k) for k in ("common_equity", "net_income", "dividends"))
    if not book or book <= 0 or not income or income <= 0 or dividend is None:
        return dict(status="INCOMPLETE", reason="Faltan patrimonio común, beneficio positivo o dividendos observados.",
                    assumptions=assumptions, method="RESIDUAL_INCOME")
    roe = income/book
    if not 0 <= dividend/income <= 1 or not .01 <= roe <= .50:
        return dict(status="INCOMPLETE", reason="ROE o reparto fuera del dominio del modelo.",
                    assumptions=assumptions, method="RESIDUAL_INCOME")
    rate = params.discount_rate
    adjustments = [0.] * params.years
    if consensus is not None:
        opening = book
        forecast_roes = []
        for point in consensus[:params.years-1]:
            expected_roe = point["net_income"]["value"]/opening
            if not -.5 <= expected_roe <= .5:
                break
            forecast_roes.append(expected_roe)
            opening *= 1+expected_roe-max(expected_roe,0)*dividend/income
        if forecast_roes:
            path = forecast_roes + np.linspace(forecast_roes[-1], rate, params.years-len(forecast_roes)+1)[1:].tolist()
            adjustments = [target-(roe+(rate-roe)*i/(params.years-1)) for i,target in enumerate(path)]
        assumptions = assumptions | dict(consensus=consensus[:len(forecast_roes)])
    values, base_book = [], book
    for year in range(1, params.years+1):
        current_roe = roe + (rate-roe)*((year-1)/(params.years-1))
        current_roe += adjustments[year-1]
        residual = book*(current_roe-rate)
        values.append(dict(year=year, book=book, roe=current_roe, residual_income=residual,
                           present_value=residual/(1+rate)**year))
        if consensus is not None and current_roe < 0:
            book *= 1+current_roe
        else:
            book *= 1+current_roe*(1-dividend/income)
    value = (base_book+sum(row["present_value"] for row in values))/shares
    def residual_price(roe_draw,rate_draw,payout_draw):
        opening = np.full(np.shape(roe_draw),base_book,dtype=float)
        equity = np.full(np.shape(roe_draw),base_book,dtype=float)
        for year in range(1,params.years+1):
            profitability = roe_draw+(rate_draw-roe_draw)*(year-1)/(params.years-1)
            profitability = profitability + adjustments[year-1]
            equity += opening*(profitability-rate_draw)/(1+rate_draw)**year
            retained = profitability*(1-payout_draw)
            if consensus is not None:
                retained = np.where(profitability<0,profitability,retained)
            opening *= 1+retained
        return equity/shares
    rng = np.random.default_rng(params.seed)
    shocks = rng.standard_normal((params.simulation_draws,3))
    roe_draw = np.clip(roe+shocks[:,0]*.025,.001,.70)
    rate_draw = np.clip(rate+shocks[:,1]*.014,.02,.50)
    payout_draw = np.clip(dividend/income+shocks[:,2]*.05,0,1)
    simulated = residual_price(roe_draw,rate_draw,payout_draw)
    if trace is not None:
        trace.update(roe=roe_draw.tolist(),rate=rate_draw.tolist(),payout=payout_draw.tolist(),price=simulated.tolist())
    uncertainty = simulation_summary(simulated,price,params.simulation_draws,definition="Supuestos de ROE, coste propio y reparto; no probabilidades de mercado")
    uncertainty["shock_standard_deviations"] = dict(roe=.025,discount_rate=.014,payout=.05)
    scenarios = {name:dict(price=float(residual_price(roe+delta,rate+rate_delta,dividend/income)),
                          roe=roe+delta,discount_rate=rate+rate_delta) for name,delta,rate_delta in
                 [("BAJISTA",-.025,.015),("BASE",0,0),("ALCISTA",.025,-min(.012,rate-.02))]}
    return dict(status="COMPLETE", method="RESIDUAL_INCOME", price=value, upside=value/price-1,
                assumptions=assumptions | {"payout":dividend/income,"terminal_roe":rate,"shares":shares,
                                          "roe_basis":"Beneficio anual / patrimonio común de cierre; aproximación para proyección"},
                projections=values, scenarios=scenarios, uncertainty=uncertainty)


def value_equity(years, price, shares, params: ModelInputs, *, financial=False, tax_reference=None, capital_assumptions=None, sector_key="GENERAL", trace=None, robust_roic=False):
    params.validate(financial=financial)
    valid_price = price is not None and isfinite(price) and price > 0
    assumptions = asdict(params) | {"discount_basis":"Tasa de escenario editable",
                                    "comparison_price":price if valid_price else None}
    if capital_assumptions:
        assumptions.update(capital_assumptions)
    incomplete = dict(status="INCOMPLETE", assumptions=assumptions)
    if not years or not shares or not isfinite(shares) or shares <= 0 or not valid_price:
        return incomplete | {"reason":"Faltan estados anuales, acciones comparables o precio positivo."}
    current = years[0]
    annual = current["values"]
    if current["balance"] == "CONFLICT":
        return incomplete | {"reason":"El balance observado no cuadra."}
    if financial:
        return _residual(annual, shares, price, params, assumptions, trace, current.get("consensus"))
    if sector_key=="REIT":
        return incomplete | {"method":"SECTOR_SPECIFIC_REQUIRED",
                             "reason":"Inmobiliario/REIT requiere NAV o AFFO conciliado; no se sustituye por FCFF industrial."}
    if sector_key=="PHARMA" and (annual.get("revenue",0)<=0 or annual.get("ebit",0)<=0):
        return incomplete | {"method":"RNPV_REQUIRED",
                             "reason":"Farma sin beneficio operativo positivo requiere rNPV del pipeline y financiación; no se extrapola FCFF."}
    required = {"revenue","ebit","tax","pretax_income","capex","depreciation","debt","cash"}
    missing = sorted(key for key in required if annual.get(key) is None or not isfinite(annual[key]))
    if missing:
        return incomplete | {"reason":"Faltan partidas para FCFF y puente a patrimonio.", "missing":missing}
    prior_index = next((i for i, row in enumerate(years[1:], 1)
                        if adjacent(current["period_end"], row["period_end"])
                        and (row["values"].get("revenue") or 0) > 0), None)
    if prior_index is None or annual["revenue"] <= 0:
        return incomplete | {"reason":"Faltan ingresos comparables de dos ejercicios consecutivos."}
    tax = ratio(annual["tax"], annual["pretax_income"])
    observed_tax = tax
    tax_basis = "OBSERVED"
    if tax is None or not 0 <= tax <= .55:
        historic_tax = [rate for row in years[1:6] if
                        (rate := ratio(row["values"].get("tax"),row["values"].get("pretax_income"))) is not None
                        and 0<=rate<=.55]
        if len(historic_tax)>=2:
            tax,tax_basis = median(historic_tax),"HISTORICAL_MEDIAN"
        elif tax_reference:
            tax,tax_basis = tax_reference["rate"],"STATUTORY"
        else:
            return incomplete | {"reason":"Tasa fiscal fuera de dominio y referencia de normalización insuficiente.",
                                 "missing_domain":["tax_rate"]}
    previous = years[prior_index]["values"]
    # A partial or differently dated statement can sit between the two comparable exercises.
    comparable = [(annual, previous)]
    comparable.extend((a["values"], b["values"]) for a, b in zip(years[prior_index:], years[prior_index+1:])
                      if (a["values"].get("revenue") or 0)>0 and (b["values"].get("revenue") or 0)>0
                      and adjacent(a["period_end"], b["period_end"]))
    growth_series = [a["revenue"]/b["revenue"]-1 for a,b in comparable]
    revenue = annual["revenue"]
    margin = annual["ebit"]/revenue
    historical_growth = median(growth_series)
    growth = min(.25, max(-.12, historical_growth))
    margin_history = [value for row in years[:5] if
                      (value := ratio(row["values"].get("ebit"),row["values"].get("revenue"))) is not None]
    terminal_margin = median(margin_history)
    cyclical = sector_key in {"SEMIS","ENERGY","MINING","CHEMICALS","AUTO","AUTOS","TRANSPORT","INDUSTRIAL"}
    if cyclical:
        margin = median(margin_history[:3])
        growth = min(growth,.12)
    working_capital = _net_reinvestment(annual,previous)
    raw_investment = (annual["capex"]-annual["depreciation"]+(working_capital or 0))/revenue
    observed_investment = [(a["capex"]-a["depreciation"]+change)/a["revenue"] for a,b in comparable[:3]
                           if {"capex","depreciation"} <= a.keys() and (change := _net_reinvestment(a,b)) is not None]
    net_investment = max(0,median(observed_investment) if len(observed_investment)>=2 else raw_investment)
    roics = [value for a,b in comparable[:5] if None not in (invested(a),invested(b)) and
             (value := ratio(nopat(a),(invested(a)+invested(b))/2)) is not None and .01<=value and (robust_roic or value<=.60)
             and (not robust_roic or min(invested(a),invested(b))>0)]
    capped = robust_roic and any(r>.60 for r in roics)
    if robust_roic:
        roics = [min(.60,r) for r in roics]
    sustainable_roic = median(roics) if len(roics)>=2 else None
    if sustainable_roic is not None and sustainable_roic<=params.terminal_growth:
        sustainable_roic = None
    liquid_investments = annual.get("short_term_investments",0)
    net_debt = annual["debt"]-annual["cash"]-liquid_investments
    non_common_claims = annual.get("minorities",0)+annual.get("preferred_equity",0)
    rate, terminal, horizon = params.discount_rate, params.terminal_growth, params.years
    variables = dict(growth=growth,historical_growth=historical_growth,recent_growth=growth_series[0],
                     operating_margin=margin,terminal_margin=terminal_margin,tax_rate=tax,
                     observed_tax_rate=observed_tax,tax_basis=tax_basis,
                     tax_reference=tax_reference["source"] if tax_basis=="STATUTORY" else None,
                     net_reinvestment_ratio=net_investment,observed_reinvestment_ratio=raw_investment,
                     terminal_roic=sustainable_roic if sustainable_roic is not None else rate,
                     terminal_roic_basis=("CAPPED_MEDIAN_60" if capped else "HISTORICAL_MEDIAN") if sustainable_roic is not None else "ASSUMED_EQUAL_TO_DISCOUNT_RATE",
                     reinvestment_basis="Máximo de reinversión histórica normalizada y necesidades crecimiento/ROIC",
                     forecast_profile="LINEAR_FADE",
                     sector_key=sector_key,forecast_basis="CYCLICAL_MEDIAN_MARGIN_AND_12_PERCENT_GROWTH_CAP" if cyclical else "HISTORICAL_NORMALISATION",
                     working_capital_change=working_capital, working_capital_basis="OBSERVED" if working_capital is not None
                     else "ASSUMED_ZERO", net_debt=net_debt, shares=shares,
                     short_term_investments=liquid_investments,
                     non_common_claims=non_common_claims,
                     non_common_claims_basis="Observed minority/preferred claims; unobserved claims excluded, require review",
                     liquid_investments_basis="OBSERVED" if "short_term_investments" in annual else "NOT_OBSERVED_EXCLUDED",
                     working_capital_definition="Activo corriente - caja - inversiones financieras corrientes - pasivo corriente + deuda corriente",
                     bridge_definition="Patrimonio común = EV - deuda + caja + inversiones corrientes - minoritarios/preferentes observados; revisar otras partidas no operativas y derechos no observados")
    plan = None
    if "consensus" in current:
        outlook = current["consensus"][:horizon-1]
        capital = operating_capital_basis(years) if current.get("capital_budget")=="OPERATING_WC_V1" else None
        plan = _forecast_plan(outlook,annual,horizon,growth,margin,terminal,terminal_margin,
                              net_investment,working_capital,capital["ratio"] if capital else None)
        variables.update(consensus=outlook,forecast_plan=plan,
            forecast_profile="CONSENSUS_THEN_NORMALISATION" if outlook else "HISTORICAL_NORMALISATION",
            reinvestment_basis="Con capex previsto y circulante observado se usa el presupuesto neto de inversión. El crecimiento adicional y el terminal se financian al ROIC.")
        if capital:
            variables["capital_budget"] = capital
            if capital["ratio"] is not None:
                variables["reinvestment_basis"] = (
                    "Con capex previsto se suma la inversión neta de amortización al circulante incremental "
                    "sobre la variación de ventas. Ambas partidas tienen suelo cero. Sin presupuesto se usa el ROIC.")
    scenarios = {}
    projections = []
    for name, g, m, r in (
        ("BAJISTA",growth-.035,margin-.025,rate+.015),
        ("BASE",growth,margin,rate),
        ("ALCISTA",growth+.035,margin+.025,max(terminal+MIN_TERMINAL_SPREAD,rate-.012)),
        ("AJUSTADO",min(growth,historical_growth,median(growth_series[:3])),min(margin,terminal_margin),rate+.01),
    ):
        end_margin = min(terminal_margin,m) if name in {"BAJISTA","AJUSTADO"} else terminal_margin
        rows, terminal_pv, ev = _dcf(revenue,g,m,tax,net_investment,r,terminal,end_margin,sustainable_roic,horizon,plan)
        equity = ev-net_debt-non_common_claims
        scenarios[name] = dict(price=equity/shares, ev=ev, equity=equity, terminal_pv=terminal_pv,
                               terminal_share=terminal_pv/ev if ev>0 else None,growth=g,margin=m,discount_rate=r)
        if name == "BASE":
            projections = rows
    sensitivity = []
    if "capital_budget" in variables:
        # Isolate margin persistence without changing published consensus years.
        margin_cases = {}
        for label, mature_margin in (("lower", terminal_margin-.01), ("higher", terminal_margin+.01),
                                     ("latest", annual["ebit"]/revenue)):
            alternative = _forecast_plan(outlook,annual,horizon,growth,margin,terminal,mature_margin,
                                         net_investment,working_capital,capital["ratio"])
            _, _, enterprise = _dcf(revenue,growth,margin,tax,net_investment,rate,terminal,
                                    mature_margin,sustainable_roic,horizon,alternative)
            margin_cases[label] = dict(margin=mature_margin, price=(enterprise-net_debt-non_common_claims)/shares)
        variables["terminal_margin_cases"] = margin_cases
    for rate_delta in (-.01,0,.01):
        alternate_rate = rate+rate_delta
        for growth_delta in (-.005,0,.005):
            alternate_growth = terminal+growth_delta
            target = None
            if alternate_rate >= alternate_growth + MIN_TERMINAL_SPREAD:
                _,_,enterprise = _dcf(revenue,growth,margin,tax,net_investment,alternate_rate,alternate_growth,
                                      terminal_margin,sustainable_roic,horizon,plan)
                target = (enterprise-net_debt-non_common_claims)/shares
            sensitivity.append(dict(discount_rate=alternate_rate,terminal_growth=alternate_growth,price=target))
    rng = np.random.default_rng(params.seed)
    changes = [(a["revenue"]/b["revenue"]-1,a["ebit"]/a["revenue"]-b["ebit"]/b["revenue"])
               for a,b in comparable if a.get("ebit") is not None and b.get("ebit") is not None]
    empirical = None
    if len(changes)>=6 and min(np.std(changes,axis=0))>1e-8:
        empirical = float(np.corrcoef(np.asarray(changes).T)[0,1])
    correlation = float(np.clip(.50 if empirical is None else .5*.50+.5*empirical,.15,.85))
    shocks = rng.standard_normal((params.simulation_draws,4))
    shocks[:,1] = correlation*shocks[:,0]+np.sqrt(1-correlation**2)*shocks[:,1]
    draws = np.asarray((growth,margin,rate,terminal))+shocks*np.asarray(DCF_SHOCK_SD)
    g, m, r, tg = draws.T
    admissible = (r>.015)&(r>=tg+MIN_TERMINAL_SPREAD)&(g>-.8)
    if plan:
        for i, step in enumerate(plan):
            admissible &= g+(tg-g)*(i/(horizon-1))+step["growth_adjustment"] > -1
    g,m,r,tg = draws[admissible].T
    times = np.arange(1,horizon+1)
    fade = (times-1)/(horizon-1)
    end_margin = terminal_margin+.5*(m-margin)
    margins = m[:,None]+(end_margin-m)[:,None]*fade
    effective_roic = sustainable_roic if sustainable_roic is not None else r
    growth_paths = g[:,None]+(tg-g)[:,None]*fade
    if plan:
        growth_paths += [step["growth_adjustment"] for step in plan]
        margins += [step["margin_adjustment"] for step in plan]
        revenue_paths = revenue*np.cumprod(1+growth_paths,axis=1)
        forecast_investment = np.column_stack([_planned_reinvestment(step,growth_paths[:,i],margins[:,i],tax,effective_roic)
                                               for i,step in enumerate(plan)])
    else:
        revenue_paths = revenue*np.cumprod(1+g[:,None]+(tg-g)[:,None]*fade,axis=1)
        forecast_investment = _terminal_reinvestment(net_investment,growth_paths,margins,tax,
                                      effective_roic if np.ndim(effective_roic)==0 else effective_roic[:,None])
    discounted = revenue_paths*(margins*(1-tax)-forecast_investment)/(1+r[:,None])**times
    terminal_capex = _terminal_reinvestment(0 if plan else net_investment,tg,end_margin,tax,effective_roic)
    terminal_cash = revenue_paths[:,-1]*(1+tg)*(end_margin*(1-tax)-terminal_capex)
    simulated = (discounted.sum(axis=1)+terminal_cash/(r-tg)/(1+r)**horizon-net_debt-non_common_claims)/shares
    if trace is not None:
        trace.update(columns=["growth","margin","discount","terminal_growth"],draws=draws.tolist(),
                     accepted_indices=np.flatnonzero(admissible).tolist(), discounted=discounted.tolist(),
                     terminal_cash=terminal_cash.tolist(),price=simulated.tolist())
    uncertainty = simulation_summary(simulated,price,params.simulation_draws,definition="Distribución de supuestos del DCF; no probabilidad de mercado")
    if uncertainty:
        uncertainty.update(shock_standard_deviations=dict(zip(
            ("growth","operating_margin","discount_rate","terminal_growth"),DCF_SHOCK_SD)),
            growth_margin_correlation=correlation,empirical_growth_margin_correlation=empirical,
            growth_margin_observations=len(changes),dependence_basis="SHRUNK_EMPIRICAL" if empirical is not None else "STRESS_ASSUMPTION")
    price_target = scenarios["BASE"]["price"]
    return dict(status="COMPLETE",method="FCFF",price=price_target,upside=price_target/price-1,
                assumptions=assumptions|variables,projections=projections,scenarios=scenarios,
                sensitivity=sensitivity,uncertainty=uncertainty)
