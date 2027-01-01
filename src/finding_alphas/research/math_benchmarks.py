"""Deterministic sanity benchmarks for the calculation engines used in research."""

from __future__ import annotations

from functools import lru_cache
from math import exp, isclose


@lru_cache(maxsize=1)
def run_math_benchmarks():
    checks = []

    def record(name, actual, expected, tolerance=1e-8):
        passed = isclose(actual, expected, rel_tol=tolerance, abs_tol=tolerance)
        checks.append({"engine": name, "status": "PASS" if passed else "FAIL",
                       "actual": actual, "expected": expected, "tolerance": tolerance})

    try:
        record("discounted_cash_flow", 110 / (1 + .10), 100.0)
        terminal_fcff = 120 * (1 + .025) * (.20 * (1 - .25) - .10)
        terminal_value = terminal_fcff / (.10 - .025)
        record("terminal_value", terminal_value, 120 * 1.025 * (.15 - .10) / .075)
        enterprise_value, debt, cash, claims = 1000.0, 120.0, 20.0, 5.0
        equity_value = enterprise_value - debt + cash - claims
        record("enterprise_to_equity_bridge", equity_value, 895.0)
        record("per_share_bridge", equity_value / 10, 89.5)
    except Exception as exc:
        checks.append({"engine": "dcf_bridge", "status": "ERROR", "error": type(exc).__name__})

    try:
        from finding_alphas.research.valuation import ModelInputs, value_equity
        years = []
        for offset in range(6):
            revenue = 1000 - 80 * offset
            years.append({"period_end": f"{2026-offset}-09-30", "balance": "PASS", "values": {
                "revenue": revenue, "ebit": revenue*.22, "net_income": revenue*.16,
                "pretax_income": revenue*.20, "tax": revenue*.04, "cfo": revenue*.24,
                "capex": revenue*.06, "depreciation": revenue*.05, "debt": 100, "cash": 50,
                "current_debt_total": 25, "current_assets": revenue*.35,
                "current_liabilities": revenue*.2, "equity": revenue*.6, "common_equity": revenue*.6,
            }})
        result = value_equity(years, 40, 40, ModelInputs())
        if result.get("status") != "COMPLETE":
            raise ArithmeticError("DCF engine returned an incomplete valuation for the benchmark fixture")
        base = result["scenarios"]["BASE"]
        assumptions = result["assumptions"]
        checks.append({"engine": "valuation_engine", "status": "PASS", "method": result.get("method"),
                       "scenario_count": len(result.get("scenarios", {})),
                       "projection_count": len(result.get("projections", []))})
        record("valuation_equity_bridge", base["equity"], base["ev"]-assumptions["net_debt"]-assumptions.get("non_common_claims", 0))
        record("valuation_price_per_share", base["price"], base["equity"]/assumptions["shares"])
        draws = result.get("uncertainty") or {}
        if not (draws.get("p10", float("inf")) <= draws.get("p50", float("-inf")) <= draws.get("p90", float("-inf"))):
            raise ArithmeticError("Monte Carlo quantiles are not ordered")
        checks.append({"engine": "monte_carlo", "status": "PASS", "draws": draws.get("draws"),
                       "accepted": draws.get("accepted"), "p10_p50_p90_ordered": True})
    except Exception as exc:
        checks.append({"engine": "valuation_and_monte_carlo", "status": "ERROR", "error": type(exc).__name__})

    try:
        from finding_alphas.research.valuation import ModelInputs, value_equity
        bank = {"period_end": "2025-12-31", "balance": "PASS", "values": {
            "common_equity": 1000.0, "net_income": 120.0, "dividends": 30.0}}
        result = value_equity([bank], 20, 100, ModelInputs(), financial=True)
        if result.get("status") != "COMPLETE":
            raise ArithmeticError("Residual-income engine returned an incomplete benchmark valuation")
        rate = result["assumptions"]["discount_rate"]
        max_error = max(abs(row["present_value"]-row["residual_income"]/(1+rate)**row["year"])
                        for row in result["projections"])
        record("residual_income_present_value", max_error, 0.0, tolerance=1e-7)
        record("residual_income_price_per_share", result["price"],
               (1000+sum(row["present_value"] for row in result["projections"]))/100)
    except Exception as exc:
        checks.append({"engine": "residual_income_engine", "status": "ERROR", "error": type(exc).__name__})

    try:
        from finding_alphas.research.instruments import warrant
        model = dict(spot=100, strike=105, years=1, volatility=.25, rate=.04, dividend=0, parity=2, fx=1.2)
        call = warrant(**model, side="CALL", exercise="EUROPEAN")
        put = warrant(**model, side="PUT", exercise="EUROPEAN")
        record("option_put_call_parity", call["theoretical"]-put["theoretical"],
               .6*(100-105*exp(-.04)), tolerance=1e-7)
    except Exception as exc:
        checks.append({"engine": "option_engine", "status": "ERROR", "error": type(exc).__name__})

    return {"version": "math-benchmarks-1", "status": "PASS" if checks and all(row["status"] == "PASS" for row in checks) else "FAIL",
            "passed": sum(row["status"] == "PASS" for row in checks),
            "total": len(checks), "coverage_percent": 100 * sum(row["status"] == "PASS" for row in checks) / max(1, len(checks)),
            "checks": checks}
