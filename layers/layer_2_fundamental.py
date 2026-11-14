"""FCFF scenarios, dual terminal valuation, multistage DDM and clean-surplus RI.

Capital comes from L3. WaccInputs is re-exported for migration compatibility.
"""
from dataclasses import asdict, replace
import numpy as np
from financial_core.capital import WaccInputs
from financial_core.conventions import discount_factors
from financial_core.valuation import equity_bridge, gordon
from layers.contracts import AnalysisContext, LayerResult
from valuation.engine import value_model
from valuation.models import Scenario


def ddm(dividend, growth, terminal_growth, ke):
    """Five high-growth years, five linear transition years, terminal at t=10."""
    if not np.all(np.isfinite([dividend, growth, terminal_growth, ke])) or dividend <= 0 or ke <= terminal_growth or growth <= -1 or terminal_growth <= -1:
        raise ValueError("Invalid DDM assumptions")
    rates = [growth]*5 + np.linspace(growth, terminal_growth, 6)[1:].tolist()
    dividends = dividend*np.cumprod(1+np.array(rates))
    target = float(np.dot(dividends, discount_factors(ke, np.arange(1, 11)))
                   +gordon(dividends[-1], terminal_growth, ke)*discount_factors(ke, 10))
    return dict(target_price=target, dividends=dividends.tolist(), stage1_growth=growth,
                terminal_growth=terminal_growth, ke=ke)


def residual_income(book_value_per_share, roe, payout, ke, years=10):
    """ROE fades to Ke by year 10; zero residual income thereafter.

    Clean surplus: BV_t=BV_(t-1)+NI_t-dividends_t. Finite excess returns
    avoid extrapolating an unjustified perpetual excess ROE.
    """
    if not np.all(np.isfinite([book_value_per_share, roe, payout, ke])) or book_value_per_share <= 0 or not 0 <= payout <= 1 or ke <= -1 or not isinstance(years, int) or not 2 <= years <= 30:
        raise ValueError("Invalid residual-income assumptions")
    book, rows, value = book_value_per_share, [], book_value_per_share
    for year, roet in enumerate(np.linspace(roe, ke, years), 1):
        ni = book*roet
        ri = ni-ke*book
        pv_ri = ri*float(discount_factors(ke, year))
        dividends = max(ni, 0.)*payout
        book_end = book+ni-dividends
        value += pv_ri
        rows.append(dict(year=year, book_start=book, roe=float(roet), net_income=ni,
                         dividends=dividends, book_end=book_end, residual_income=ri,
                         discount_factor=float(discount_factors(ke, year)), pv_residual_income=pv_ri))
        book = book_end
    return dict(target_price=float(value), projection=rows, terminal_residual_income=0.,
                book_value_per_share=book_value_per_share, roe=roe, payout=payout, ke=ke,
                qualification="ROE converge a Ke; no se extrapola un exceso de ROE perpetuo. Payout es un supuesto sostenible.")


def shock_price(model, wacc, growth):
    return value_model(replace(model, scenario=Scenario.BASE, wacc_override=wacc, g_terminal=growth)).target_price


def run(ctx: AnalysisContext) -> LayerResult:
    m = ctx.assumptions
    capital = ctx.results[3].metrics
    m = replace(m, ke_override=capital["ke"], wacc_override=capital["wacc"])
    f = ctx.data.get("fundamentals", {})
    financial = str(f.get("sector") or "").lower() in {"financials", "financial services", "financial"} or f.get("report_type") in {"banking", "insurance"}
    metrics, warnings = {}, []
    if financial:
        warnings.append("FCFF no activado para financieras: deuda y reinversión operativas requieren un modelo específico.")
    else:
        scenarios = {}
        for scenario in Scenario:
            r = value_model(replace(m, scenario=scenario))
            terminal_time = m.n_years if m.discount.value != "stub" else m.stub_fraction+m.n_years-1
            multiple = ctx.config.exit_multiple
            exit_price = None
            if multiple is not None:
                if multiple <= 0:
                    raise ValueError("Positive exit EV/EBITDA required")
                exit_ev = float(r.pv_fcff.sum()+(r.ebit[-1]+r.da[-1])*multiple*discount_factors(r.wacc, terminal_time))
                exit_price = float(equity_bridge(exit_ev, m.gross_debt, m.cash, m.lease_pv,
                                   max(m.unfunded_pension, 0.), m.minorities, m.associates, r.nol_pv,m.non_operating_assets)/r.diluted_shares)
            scenarios[scenario.value] = dict(target_price=r.target_price, exit_target_price=exit_price,
                ev=r.ev, equity_value=r.equity_value, pv_terminal=r.pv_tv, terminal_share=r.pv_tv/r.ev if r.ev else None,
                fcff=r.fcff.tolist(), pv_fcff=r.pv_fcff.tolist(), revenue=r.revenue.tolist(), ebit=r.ebit.tolist(),
                nopat=r.nopat.tolist(), depreciation=r.da.tolist(), capex=r.capex.tolist(),
                nwc=r.nwc.tolist(), delta_nwc=r.delta_nwc.tolist(), invested_capital=r.invested_capital.tolist(),
                discount_exponents=r.discount_exponents.tolist(), terminal_value=r.tv,terminal_fcff=r.terminal_fcff,terminal_components=r.terminal_components,
                roic=r.roic.tolist(), diluted_shares=r.diluted_shares, nol_pv=r.nol_pv,
                nol_shields=r.nol_shields.tolist(), flags=r.flags)
        base = value_model(replace(m, scenario=Scenario.BASE))
        weighted = sum(ctx.config.scenario_probabilities[k]*v["target_price"] for k, v in scenarios.items())
        metrics.update(scenarios=scenarios, base_price=base.target_price, scenario_weighted_price=weighted,
                       wacc=base.wacc, ke=base.ke, kd=base.kd, g_terminal=m.g_terminal,
                       projected_growth=m.pad(m.growth, .03), projected_roic=base.roic.tolist(),
                       sensitivity={"wacc": base.sensitivity_wacc, "growth": base.sensitivity_g, "prices": base.sensitivity_price},
                       shock_price=shock_price(m, base.wacc+.01, m.g_terminal-.005),
                       bridge=dict(ev=base.ev, cash=m.cash, debt=m.gross_debt, leases=m.lease_pv,non_operating_assets=m.non_operating_assets,
                                   pension=max(m.unfunded_pension, 0.), minorities=m.minorities,
                                   associates=m.associates, nol_pv=base.nol_pv, equity=base.equity_value),
                       target_range=[min(x["target_price"] for x in scenarios.values()), max(x["target_price"] for x in scenarios.values())])
        metrics["terminal_policy"]=dict(method="stable_operating_ratios",formula="(NOPAT_n + D&A_n − Capex_n) × (1+g) − NWC_n × g",
            terminal_fcff=base.terminal_fcff,components=base.terminal_components,
            note="First stable-period FCFF; final operating ratios and NWC balance grow at g. The last explicit ΔNWC is not blindly perpetuated. Terminal ROIC is not inferred or forced to support the market quote.")
        if ctx.config.exit_multiple is None:
            warnings.append("Terminal por múltiplo no calculado: falta EV/EBITDA de salida del analista.")
        warnings.extend(base.flags)
        if base.ev > 0 and base.pv_tv/base.ev > .75:
            warnings.append("Más del 75% del EV procede del terminal: alta dependencia de WACC, g y reinversión.")
    payout, dividend, dividend_growth = f.get("payout_ratio"), f.get("dividend_per_share"), f.get("dividend_growth")
    if dividend is not None and dividend > 0 and dividend_growth is not None and capital["ke"]>m.g_terminal and ((payout is not None and payout > .3) or f.get("mature") or str(f.get("sector") or "").lower() in {"utilities", "real estate"}):
        metrics["ddm"] = ddm(dividend, dividend_growth, m.g_terminal, capital["ke"])
    else:
        warnings.append("DDM no activado: falta dividendo positivo, crecimiento de DPS reportado/supuesto explícito o criterio de payout/madurez. El crecimiento de ingresos no sustituye al del dividendo.")
    if financial and (f.get("book_value_per_share") or 0) > 0 and f.get("roe") is not None and payout is not None and 0 <= payout <= 1:
        metrics["residual_income"] = residual_income(f["book_value_per_share"], f["roe"], payout, capital["ke"], max(m.years(),2))
    elif financial:
        return LayerResult.skipped(2, "Fundamental", "Financiera sin book value positivo, ROE o payout sostenible entre 0 y 100% para Residual Income")
    target = metrics.get("scenario_weighted_price")
    if financial:
        target = metrics["residual_income"]["target_price"]
    return LayerResult(2, "Fundamental", confidence=.85*ctx.data_quality, target_price=target,
                       metrics=metrics, warnings=warnings,
                       methodology="FCFF descontado al WACC L3; escenarios ponderados; Gordon y salida separados; DDM a Ke; RI clean surplus")
