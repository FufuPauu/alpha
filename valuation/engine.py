"""Institutional DCF / APV / EVA math engine."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from valuation.models import DCFAssumptions, DiscountConvention, ModelType, ValuationMethod, apply_scenario
from financial_core.capital import WaccInputs, hamada_unlever, hamada_relever, wacc_cost
from financial_core.conventions import discount_factors
from financial_core.valuation import equity_bridge, fcff as compute_fcff, treasury_stock_diluted,normalized_terminal_fcff


@dataclass
class DCFResult:
    years: list[int]
    revenue: np.ndarray
    mrr: np.ndarray | None
    ebit: np.ndarray
    nopat: np.ndarray
    da: np.ndarray
    capex: np.ndarray
    nwc: np.ndarray
    delta_nwc: np.ndarray
    deferred_revenue: np.ndarray
    fcff: np.ndarray
    interest: np.ndarray
    debt: np.ndarray
    ke: float
    kd: float
    beta_u: float
    beta_l_target: float
    wacc: float
    wacc_real: float
    ke_u: float
    tv: float
    terminal_fcff: float
    terminal_components: dict[str,float]
    ev: float
    ev_year_end: float
    ev_mid_year: float
    equity_value: float
    diluted_shares: float
    target_price: float
    discount_exponents: np.ndarray
    pv_fcff: np.ndarray
    pv_tv: float
    roic: np.ndarray
    reinvestment_rate: np.ndarray
    implied_g: np.ndarray
    g_consistent: bool
    nol_pv: float
    nol_shields: np.ndarray
    apv: float
    pv_unlevered: float
    pv_tax_shield_miles_ezzell: float
    eva: np.ndarray
    ev_eva: float
    invested_capital: np.ndarray
    net_debt_adjusted: float
    sensitivity_wacc: list[float]
    sensitivity_g: list[float]
    sensitivity_price: list[list[float]]
    flags: list[str] = field(default_factory=list)
    assumptions: DCFAssumptions | None = None


def _as_array(values: list[float]) -> np.ndarray:
    return np.asarray(values, dtype=float)


def fisher_nominal(wacc_real: float, inflation: float) -> float:
    return (1.0 + wacc_real) * (1.0 + inflation) - 1.0


def fisher_real(wacc_nominal: float, inflation: float) -> float:
    return (1.0 + wacc_nominal) / (1.0 + inflation) - 1.0


def discount_exponents(n: int, convention: DiscountConvention, stub: float) -> np.ndarray:
    stub = min(max(float(stub), 0.05), 1.0)
    t = np.arange(1, n + 1, dtype=float)
    if convention == DiscountConvention.MID_YEAR:
        return stub + (t - 1.0) - 0.5
    if convention == DiscountConvention.STUB:
        return stub + (t - 1.0)
    return t


def project_revenue(model: DCFAssumptions) -> tuple[np.ndarray, np.ndarray | None]:
    n = model.years()
    growth = _as_array(model.pad(model.growth, 0.05))
    if model.model_type == ModelType.SAAS:
        mrr = np.zeros(n)
        prev = model.mrr0
        news = model.pad(model.mrr_new, 0.0)
        churn = model.pad(model.mrr_churn, 0.0)
        exp = model.pad(model.mrr_expansion, 0.0)
        for i in range(n):
            prev = prev + news[i] - churn[i] + exp[i]
            mrr[i] = max(prev, 0.0)
        return mrr * 12.0, mrr
    if model.model_type == ModelType.NICHE and model.segments:
        total = np.zeros(n)
        for seg in model.segments:
            g = _as_array(model.pad(seg.growth, 0.05))
            if seg.use_units:
                units = seg.units0
                asp = seg.asp0
                for i in range(n):
                    units *= 1.0 + g[i]
                    total[i] += units * asp
            else:
                rev = seg.revenue0
                for i in range(n):
                    rev *= 1.0 + g[i]
                    total[i] += rev
        return total, None
    revenue = np.zeros(n)
    prev = model.revenue0
    for i in range(n):
        prev = prev * (1.0 + growth[i])
        revenue[i] = prev
    return revenue, None


def _debt_path(model: DCFAssumptions, n: int) -> np.ndarray:
    if model.debt_end and len(model.debt_end) >= n:
        return _as_array(model.debt_end[:n])
    debt = np.zeros(n)
    prev = model.gross_debt
    g = _as_array(model.pad(model.growth, 0.03))
    for i in range(n):
        prev = prev * (1.0 + min(g[i], model.g_terminal))
        debt[i] = prev
    return debt


def value_model(raw: DCFAssumptions) -> DCFResult:
    model = apply_scenario(raw)
    if model.method != ValuationMethod.WACC:
        raise ValueError("APV/EVA no están disponibles como método de precio: sus campos son diagnósticos parciales del análisis WACC. Selecciona WACC explícitamente; no se sustituye el método solicitado de forma silenciosa.")
    if not 1 <= model.n_years <= 15:
        raise ValueError("Projection years must be 1..15")
    if any(not np.isfinite(v) for v in vars(model).values() if isinstance(v, (int, float))):
        raise ValueError("All scalar assumptions must be finite")
    if min(model.da_pct_sales, model.capex_pct_sales, model.lease_pv, model.deferred_revenue0, model.non_operating_assets) < 0:
        raise ValueError("Depreciation, Capex, leases, deferred revenue and non-operating assets must be nonnegative")
    for name in ("da_forecast", "capex_forecast", "nwc_forecast"):
        values = getattr(model, name)
        if values is not None and (not values or any(not np.isfinite(v) for v in values)):
            raise ValueError(f"{name} must contain finite forecast ratios")
        if name != "nwc_forecast" and values is not None and any(v < 0 for v in values):
            raise ValueError(f"{name} must be nonnegative")
    if model.scenario_terminal_shift < 0:
        raise ValueError("Scenario terminal shift must be nonnegative")
    if not 0 < model.stub_fraction <= 1 or model.deferred_revenue_growth <= -1:
        raise ValueError("Invalid stub fraction or deferred revenue growth")
    if not model.use_nominal:
        raise ValueError("Real cash-flow mode requires explicit real forecasts; use nominal inputs")
    scalars = (model.revenue0, model.market_price, model.shares_basic, model.cash,
               model.gross_debt, model.tax_rate, model.g_terminal, model.nol_balance)
    if not np.all(np.isfinite(scalars)) or min(model.market_price, model.shares_basic, model.revenue0) <= 0:
        raise ValueError("Finite inputs and positive price, shares and revenue required")
    if model.nol_balance < 0 or model.g_terminal <= -1 or model.cash < 0 or model.gross_debt < 0:
        raise ValueError("Invalid cash, debt, NOL or terminal growth")
    if model.stub_fraction < .5 and model.discount == DiscountConvention.MID_YEAR:
        raise ValueError("Mid-year stub < 0.5 would discount cash flows before valuation date")
    if any(not np.isfinite(x) or x <= -1 for x in model.growth) or any(not np.isfinite(x) for x in model.ebit_margin):
        raise ValueError("Invalid growth or margin forecast")
    n = model.years()
    tax = model.tax_rate
    revenue, mrr = project_revenue(model)
    margins = _as_array(model.pad(model.ebit_margin, 0.18))
    ebit = revenue * margins
    nopat = ebit - np.maximum(ebit, 0.)*tax
    da = revenue * np.asarray(model.pad(model.da_forecast or [model.da_pct_sales],model.da_pct_sales))
    capex = revenue * np.asarray(model.pad(model.capex_forecast or [model.capex_pct_sales],model.capex_pct_sales))

    deferred = np.zeros(n)
    prev_def = model.deferred_revenue0
    for i in range(n):
        prev_def *= 1.0 + model.deferred_revenue_growth
        deferred[i] = prev_def
    nwc_op = revenue * np.asarray(model.pad(model.nwc_forecast or [model.nwc_pct_sales],model.nwc_pct_sales)) - deferred
    nwc = nwc_op
    prev_nwc = model.nwc0 - model.deferred_revenue0
    delta_nwc = np.zeros(n)
    for i in range(n):
        delta_nwc[i] = nwc[i] - prev_nwc
        prev_nwc = nwc[i]

    fcff = compute_fcff(ebit, tax, da, capex, delta_nwc)
    if not all(np.isfinite(values).all() for values in (revenue,ebit,nopat,da,capex,nwc,delta_nwc,fcff)):
        raise ValueError("Projection exceeds finite numerical range; inspect revenue growth, margins and operating-capital ratios")

    e_mkt = max(model.equity_value_market, 1e-9)
    d_mkt = max(model.debt_value_market, 0.0)
    d_e = d_mkt / e_mkt
    target_de = model.target_d_e if model.target_d_e is not None else d_e
    capital = WaccInputs(model.rf, model.erp, model.beta_levered, model.kd,
                         model.equity_value_market, model.debt_value_market, tax, model.target_d_e,country_risk_premium=model.country_risk_premium).calculate()
    beta_u, beta_l = capital["beta_u"], capital["beta_l"]
    ke = capital["ke"] if model.ke_override is None else model.ke_override
    ke_u = capital["ke_u"]
    wacc = capital["wacc"] if model.wacc_override is None else model.wacc_override
    wacc_real = fisher_real(wacc, model.inflation)

    if wacc <= model.g_terminal:
        raise ValueError("WACC must exceed perpetual growth g.")

    exponents = discount_exponents(n, model.discount, model.stub_fraction)
    dfs = discount_factors(wacc, exponents)
    pv_fcff = fcff * dfs
    terminal_fcff=float(normalized_terminal_fcff(nopat[-1],da[-1],capex[-1],nwc[-1],model.g_terminal))
    terminal_components=dict(nopat=float(nopat[-1]*(1+model.g_terminal)),depreciation=float(da[-1]*(1+model.g_terminal)),
        capex=float(capex[-1]*(1+model.g_terminal)),delta_nwc=float(nwc[-1]*model.g_terminal))
    terminal_components.update(reinvestment=terminal_components["capex"]-terminal_components["depreciation"]+terminal_components["delta_nwc"],fcff=terminal_fcff)
    tv = terminal_fcff / (wacc - model.g_terminal)
    terminal_time = float(n if model.discount != DiscountConvention.STUB else model.stub_fraction+n-1)
    terminal_df = float(discount_factors(wacc, terminal_time))
    pv_tv = tv * terminal_df
    ev = float(pv_fcff.sum() + pv_tv)

    exp_ye = discount_exponents(n, DiscountConvention.YEAR_END, 1.0)
    exp_my = discount_exponents(n, DiscountConvention.MID_YEAR, 1.0)
    ev_year_end = float((fcff / np.power(1.0 + wacc, exp_ye)).sum() + tv / ((1.0 + wacc) ** exp_ye[-1]))
    ev_mid_year = float((fcff / np.power(1.0 + wacc, exp_my)).sum() + tv / ((1.0 + wacc) ** n))

    remaining_nol = model.nol_balance
    nol_shields = np.zeros(n)
    for i in range(n):
        used = min(max(ebit[i], 0.0), remaining_nol)
        nol_shields[i] = used * tax
        remaining_nol = max(remaining_nol - used, 0.0)
    nol_pv = float((nol_shields / np.power(1.0 + wacc, exponents)).sum())

    debt = _debt_path(model, n)
    interest = np.zeros(n)
    prev_d = model.gross_debt
    for i in range(n):
        interest[i] = model.kd * (prev_d + debt[i]) / 2.0
        prev_d = debt[i]

    dfs_u = 1.0 / np.power(1.0 + ke_u, exponents)
    tv_u = terminal_fcff / (ke_u - model.g_terminal) if ke_u > model.g_terminal else tv
    pv_unlevered = float((fcff * dfs_u).sum() + tv_u * discount_factors(ke_u, terminal_time))
    shields = interest * tax
    me_df = np.zeros(n)
    for i in range(n):
        if i == 0:
            me_df[i] = 1.0 / ((1.0 + model.kd) ** exponents[i])
        else:
            me_df[i] = 1.0 / ((1.0 + model.kd) ** exponents[0]) / ((1.0 + ke_u) ** (exponents[i] - exponents[0]))
    pv_me = float((shields * me_df).sum())
    apv = pv_unlevered + pv_me + nol_pv

    ic = np.zeros(n)
    prev_ic = model.invested_capital0
    roic = np.full(n,np.nan)
    reinv = np.full(n,np.nan)
    implied_g = np.full(n,np.nan)
    eva = np.zeros(n)
    for i in range(n):
        # A zero/negative operating-capital denominator is not evidence of a
        # zero operating return. Report ROIC as unavailable in that domain.
        roic[i] = nopat[i] / prev_ic if prev_ic > 0 else np.nan
        reinv_amt = capex[i] - da[i] + delta_nwc[i]
        reinv[i] = reinv_amt / nopat[i] if nopat[i] != 0 else np.nan
        implied_g[i] = roic[i] * reinv[i]
        # This identity remains defined when ROIC itself is not interpretable.
        eva[i] = nopat[i]-wacc*prev_ic
        prev_ic = prev_ic + reinv_amt
        ic[i] = prev_ic
    # EVA identity requires a reconciled terminal capital claim and end-year
    # capital accounting. A separate Gordon perpetuity of EVA breaks equivalence.
    tv_eva = tv-ic[-1]
    ev_eva = float(model.invested_capital0 + (eva*discount_factors(wacc, np.arange(1,n+1))).sum()
                   +tv_eva*discount_factors(wacc, n))

    net_debt_adj = (
        model.gross_debt
        + model.lease_pv
        + max(model.unfunded_pension, 0.0)
        - model.cash
    )
    equity = float(equity_bridge(ev, model.gross_debt, model.cash, model.lease_pv,
                   max(model.unfunded_pension, 0.), model.minorities, model.associates, nol_pv,model.non_operating_assets))
    diluted = treasury_stock_diluted(
        model.shares_basic, model.options_rsu, model.sbc_proceeds, model.market_price
    )
    price = equity / diluted
    if not np.isfinite([tv,pv_tv,ev,equity,diluted,price]).all():
        raise ValueError("Valuation exceeds finite numerical range; inspect terminal spread, balances and diluted shares")

    flags: list[str] = []
    if model.g_terminal >= wacc:
        flags.append("g perpetuo >= WACC: TV no definido de forma estable.")
    if wacc-model.g_terminal<=.001:
        flags.append("Spread WACC−g ≤10bps: terminal extremadamente sensible. Monte Carlo excluye ese dominio por estabilidad numérica.")
    recent_roic=roic[-3:][np.isfinite(roic[-3:])]
    if len(recent_roic) and model.g_terminal > float(np.mean(recent_roic)) + 1e-9:
        flags.append("g terminal > ROIC medio reciente: reinversión inconsistente en perpetuidad.")
    if not np.isfinite(roic).all():
        flags.append("ROIC no disponible en años con capital operativo inicial no positivo; no se interpreta como rentabilidad cero.")
    if not np.isfinite(reinv).all():
        flags.append("Tasa de reinversión no definida con NOPAT cero; g=ROIC×reinversión no se certifica en esos años.")
    if np.isfinite(implied_g[-1]) and abs(implied_g[-1] - model.g_terminal) > 0.015:
        flags.append(
            f"g asumido ({model.g_terminal:.1%}) vs g=ROIC×reinversión ({implied_g[-1]:.1%}) en el año n."
        )
    if np.any(fcff < 0):
        flags.append("Hay años con FCFF negativo.")
    if ev_mid_year + 1e-6 < ev_year_end:
        flags.append("Mid-year EV < year-end EV: revisar convención o WACC.")

    wacc_grid = [wacc + bp / 10000.0 for bp in range(-100, 125, 25)]
    g_grid = [model.g_terminal + bp / 10000.0 for bp in range(-50, 75, 25)]
    matrix: list[list[float]] = []
    for w in wacc_grid:
        row: list[float] = []
        for g in g_grid:
            if w <= g:
                row.append(float("nan"))
                continue
            terminal_fcff_s=float(normalized_terminal_fcff(nopat[-1],da[-1],capex[-1],nwc[-1],g))
            tv_s = terminal_fcff_s / (w - g)
            dfs_s = 1.0 / np.power(1.0 + w, exponents)
            ev_s = float((fcff * dfs_s).sum() + tv_s * discount_factors(w, terminal_time))
            # The tax shield's cash amounts are fixed for this operating case,
            # but their present value changes with the discount rate.
            nol_pv_s = float(np.dot(nol_shields, dfs_s))
            eq_s = ev_s - net_debt_adj - model.minorities + model.associates + nol_pv_s+model.non_operating_assets
            row.append(eq_s / diluted)
        matrix.append(row)

    finite_roic=roic[np.isfinite(roic)]
    g_ok = bool(len(finite_roic) and model.g_terminal <= float(np.max(finite_roic)) + 1e-9 and wacc > model.g_terminal)

    return DCFResult(
        years=list(range(1, n + 1)),
        revenue=revenue,
        mrr=mrr,
        ebit=ebit,
        nopat=nopat,
        da=da,
        capex=capex,
        nwc=nwc,
        delta_nwc=delta_nwc,
        deferred_revenue=deferred,
        fcff=fcff,
        interest=interest,
        debt=debt,
        ke=ke,
        kd=model.kd,
        beta_u=beta_u,
        beta_l_target=beta_l,
        wacc=wacc,
        wacc_real=wacc_real,
        ke_u=ke_u,
        tv=tv,
        terminal_fcff=terminal_fcff,
        terminal_components=terminal_components,
        ev=ev,
        ev_year_end=ev_year_end,
        ev_mid_year=ev_mid_year,
        equity_value=equity,
        diluted_shares=diluted,
        target_price=price,
        discount_exponents=exponents,
        pv_fcff=pv_fcff,
        pv_tv=pv_tv,
        roic=roic,
        reinvestment_rate=reinv,
        implied_g=implied_g,
        g_consistent=g_ok,
        nol_pv=nol_pv,
        nol_shields=nol_shields,
        apv=apv,
        pv_unlevered=pv_unlevered,
        pv_tax_shield_miles_ezzell=pv_me,
        eva=eva,
        ev_eva=ev_eva,
        invested_capital=ic,
        net_debt_adjusted=net_debt_adj,
        sensitivity_wacc=wacc_grid,
        sensitivity_g=g_grid,
        sensitivity_price=matrix,
        flags=flags,
        assumptions=model,
    )
