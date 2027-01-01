"""Independent arithmetic gate for research snapshots and report delivery."""

from __future__ import annotations

from math import isfinite
from .financial_hub_pipeline import verify_capture


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _check(checks, code, actual, expected, *, tolerance=None):
    if not (_number(actual) and _number(expected)):
        checks.append({"code": code, "status": "MISSING_TRACE", "actual": actual, "expected": expected})
        return
    tolerance = tolerance if tolerance is not None else max(1e-7, 1e-8*max(abs(actual), abs(expected), 1.0))
    error = abs(actual-expected)
    checks.append({"code": code, "status": "PASS" if error <= tolerance else "FAIL",
                   "actual": actual, "expected": expected, "absolute_error": error,
                   "tolerance": tolerance})


def review_snapshot(snapshot):
    """Recalculate valuation identities from stored traces; fail closed on missing lineage."""
    checks = []
    source = snapshot.get("data_source_policy")
    captures = snapshot.get("financial_hub_mcp", {}).get("captures", [])
    source_ok = (source == "FINANCIAL_HUB_MCP_ONLY" and bool(captures) and
                 all(row.get("source") == "financial-hub-mcp" and verify_capture(row) for row in captures))
    checks.append({"code": "SOLE_FINANCIAL_HUB_LINEAGE", "status": "PASS" if source_ok else "FAIL",
                   "actual": source, "capture_count": len(captures)})

    audit = snapshot.get("pre_delivery_audit") or {}
    for field, code in (("thesis_review", "THESIS_REVIEW"),
                        ("subjectivity_review", "SUBJECTIVITY_REVIEW"),
                        ("failure_review", "FAILURE_MODE_REVIEW")):
        item = audit.get(field) or {}
        passed = item.get("status") == "PASS" and bool(item.get("evidence"))
        checks.append({"code": code, "status": "PASS" if passed else "MISSING_TRACE",
                       "actual": item.get("status"), "expected": "PASS_WITH_EVIDENCE"})

    families = ("quantitative", "heuristic", "stochastic", "probabilistic")
    model_results = audit.get("independent_models") or {}
    missing_families = [name for name in families
                        if not isinstance(model_results.get(name), dict)
                        or model_results[name].get("status") != "COMPLETED"
                        or "result" not in model_results[name]]
    checks.append({"code": "INDEPENDENT_MODEL_FAMILIES",
                   "status": "PASS" if not missing_families else "MISSING_TRACE",
                   "actual": sorted(model_results), "missing": missing_families})
    synthesis = audit.get("agent_synthesis") or {}
    synthesis_ok = (synthesis.get("status") == "COMPLETED"
                    and all(name in (synthesis.get("included_models") or []) for name in families))
    checks.append({"code": "AGENT_SYNTHESIS", "status": "PASS" if synthesis_ok else "MISSING_TRACE",
                   "actual": synthesis.get("status"), "expected": "COMPLETED_WITH_ALL_FAMILIES"})

    valuation = snapshot.get("valuation") or {}
    assumptions = valuation.get("assumptions") or {}
    scenarios = valuation.get("scenarios") or {}
    shares = assumptions.get("shares")
    net_debt = assumptions.get("net_debt")
    claims = assumptions.get("non_common_claims", 0)
    projections = valuation.get("projections") or []
    base = scenarios.get("BASE") or {}

    if valuation.get("method") == "FCFF":
        rate = base.get("discount_rate")
        present_values = []
        for row in projections:
            year, fcff, pv = row.get("year"), row.get("fcff"), row.get("present_value")
            if _number(year) and _number(fcff) and _number(rate):
                expected_pv = fcff/(1+rate)**year
                _check(checks, f"FCFF_PV_YEAR_{year}", pv, expected_pv)
                if _number(pv):
                    present_values.append(pv)
            else:
                _check(checks, f"FCFF_PV_YEAR_{year}", None, None)
        if len(present_values) == len(projections) and _number(base.get("terminal_pv")):
            _check(checks, "BASE_ENTERPRISE_VALUE", base.get("ev"), sum(present_values)+base["terminal_pv"])
        else:
            _check(checks, "BASE_ENTERPRISE_VALUE", None, None)
        if _number(shares) and shares > 0 and _number(net_debt) and _number(claims):
            expected_equity = base.get("ev")-net_debt-claims if _number(base.get("ev")) else None
            _check(checks, "BASE_EQUITY_BRIDGE", base.get("equity"), expected_equity)
            _check(checks, "BASE_VALUE_PER_SHARE", base.get("price"),
                   expected_equity/shares if _number(expected_equity) else None)
            _check(checks, "VALUATION_PRICE_MATCH", valuation.get("price"), base.get("price"))
        else:
            _check(checks, "BASE_EQUITY_BRIDGE", None, None)
    elif valuation.get("method") == "RESIDUAL_INCOME":
        rate = assumptions.get("discount_rate")
        present_values = []
        for row in projections:
            year, residual, pv = row.get("year"), row.get("residual_income"), row.get("present_value")
            if _number(year) and _number(residual) and _number(rate):
                expected_pv = residual/(1+rate)**year
                _check(checks, f"RESIDUAL_PV_YEAR_{year}", pv, expected_pv)
                if _number(pv):
                    present_values.append(pv)
            else:
                _check(checks, f"RESIDUAL_PV_YEAR_{year}", None, None)
        annual = snapshot.get("annual") or []
        opening_book = annual[0].get("values", {}).get("common_equity") if annual else None
        if _number(opening_book) and _number(shares) and shares > 0 and len(present_values) == len(projections):
            _check(checks, "RESIDUAL_INCOME_VALUE_PER_SHARE", valuation.get("price"),
                   (opening_book+sum(present_values))/shares)
        else:
            _check(checks, "RESIDUAL_INCOME_VALUE_PER_SHARE", None, None)
    else:
        checks.append({"code": "VALUATION_METHOD", "status": "MISSING_TRACE", "actual": valuation.get("method")})

    comparison = assumptions.get("comparison_price")
    if _number(valuation.get("price")) and _number(comparison) and comparison > 0:
        _check(checks, "UPSIDE_IDENTITY", valuation.get("upside"), valuation["price"]/comparison-1)
    else:
        _check(checks, "UPSIDE_IDENTITY", None, None)
    for name, scenario in scenarios.items():
        if not isinstance(scenario, dict):
            continue
        if valuation.get("method") == "FCFF":
            terminal, ev = scenario.get("terminal_pv"), scenario.get("ev")
            code = f"TERMINAL_SHARE_{name}"
            if not (_number(terminal) and _number(ev)):
                _check(checks, code, None, None)
            elif ev > 0:
                _check(checks, code, scenario.get("terminal_share"), terminal/ev)
            else:
                # The DCF reports no contribution percentage for a nonpositive EV.
                valid = "terminal_share" in scenario and scenario["terminal_share"] is None
                checks.append(dict(code=code, status="PASS" if valid else "FAIL",
                                   actual=scenario.get("terminal_share"), expected=None,
                                   reason="NONPOSITIVE_ENTERPRISE_VALUE"))

    if snapshot.get("hub_parameters") or snapshot.get("version","").startswith("research-3"):
        try:
            if not source_ok:
                raise ValueError("Capturas inválidas")
            replay(snapshot, checks)
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, OSError, AttributeError):
            checks.append(dict(code="MCP_REPLAY",status="FAIL"))

    failures = sum(row["status"] == "FAIL" for row in checks)
    missing = sum(row["status"] == "MISSING_TRACE" for row in checks)
    status = "APPROVED" if source_ok and failures == 0 and missing == 0 else "REJECTED"
    return {"version": "mathematical-approval-1", "status": status, "checks": checks,
            "failures": failures, "missing_traces": missing,
            "delivery_allowed": status == "APPROVED"}



def replay(snapshot, checks):
    """Rebuild live inputs from raw packets, never from supplied model traces."""
    from datetime import datetime
    from .hub_inputs import decode
    from .hub_committee import committee
    from .context import research_scope
    from .valuation import ModelInputs, value_equity
    from .security import security_identity

    src = snapshot["financial_hub_mcp"]
    stamp = datetime.fromisoformat(src["captured_at"])
    symbol = snapshot["symbol"]
    capital_budget = snapshot.get("version")=="research-3.6-hub"
    forward_inputs = capital_budget or snapshot.get("version")=="research-3.5-hub"
    sector_models = forward_inputs or snapshot.get("version")=="research-3.4.1-hub"
    enhanced = sector_models or snapshot.get("version")=="research-3.4-hub"
    modern = enhanced or snapshot.get("version")=="research-3.3-hub"
    profile, listing, quote, years, series, view = decode(src["captures"], symbol, stamp, modern=modern,
        sector_models=sector_models, forward_inputs=forward_inputs, capital_budget=capital_budget)
    if modern:
        from .hub_fx import reference_fx
        from .hub_neural import calibrated, walk_forward
        lineage = snapshot["fx_lineage"]
        fx_stamp = datetime.fromisoformat(lineage["captured_at"])
        fx = reference_fx(lineage["captures"],quote.currency,view["dates"][-1],fx_stamp)
        valid = (stamp <= fx_stamp <= datetime.fromisoformat(snapshot["as_of"]) and fx == snapshot["fx"])
        checks.append(dict(code="MCP_FX",status="PASS" if valid else "FAIL"))
        replay = (calibrated if enhanced else walk_forward)(view)
        if "error_patterns" in snapshot["neural_validation"]:
            from .hub_neural import error_patterns
            replay["error_patterns"] = error_patterns(replay)
        checks.append(dict(code="NEURAL_REPLAY",status="PASS" if replay==snapshot["neural_validation"] else "FAIL"))
    if modern or snapshot.get("version")=="research-3.2-hub":
        from .hub_engines import prepare, verify_external
        packet = prepare(symbol,profile,series,view,stamp)
        ok = (len(src["captures"]) in (9,10,11) and verify_external(snapshot["external_engines"],packet)
              and snapshot["company"]==profile | dict(source=quote.source))
        checks.append(dict(code="MCP_EXTERNAL_ENGINE_INPUT_AND_OUTPUT",status="PASS" if ok else "FAIL"))
    scope = research_scope(profile, profile["sector"], symbol=symbol, listing=listing)
    financial = scope["sector_key"] in {"BANKS","INSURANCE"}
    if enhanced:
        if sector_models and financial!=bool(profile.get("book_equity_proxy")):
            raise ValueError("Modelo sectorial incompatible")
        from .hub_macro import context
        from .hub_thesis import price_model, thesis
        lineage = snapshot["macro_lineage"]
        macro = context(lineage,quote.currency)
        valid = (fx_stamp<=datetime.fromisoformat(lineage["captured_at"])<=datetime.fromisoformat(snapshot["as_of"])
                 and macro==snapshot["macro"] and scope==snapshot["research_scope"])
        checks.append(dict(code="MCP_MACRO",status="PASS" if valid else "FAIL"))
        args = (ModelInputs(**snapshot["hub_parameters"]),macro,years,float(quote.price),financial,scope["sector_key"])
        valuation = price_model(*args)
        checks.append(dict(code="THESIS_REPLAY",status="PASS" if thesis(valuation,*args)==snapshot["thesis"] else "FAIL"))
    else:
        valuation = value_equity(years, float(quote.price), years[0]["values"]["shares_outstanding"],
                                 ModelInputs(**snapshot["hub_parameters"]),financial=financial,sector_key=scope["sector_key"])
    audit = committee(view, valuation, years, snapshot.get("neural_checkpoint"),
                      legacy="aggregation" not in snapshot["pre_delivery_audit"]["agent_synthesis"])
    for code, ok in (
        ("MCP_IDENTITY",security_identity(symbol,profile,listing)["common_equity_model_allowed"]
         and snapshot["isin"]==listing.get("isin") and snapshot["name"]==profile["longName"]
         and snapshot["financial"]==financial and snapshot["reporting_currency"]==quote.currency),
        ("MCP_QUOTE",quote.document()==snapshot["quote"]),
        ("MCP_STATEMENTS",years==snapshot["annual"]),
        ("CAUSAL_FILTER",view==snapshot["filter_trace"]),
        ("VALUATION_REPLAY",valuation==snapshot["valuation"]),
        ("AGENT_REPLAY",audit==snapshot["pre_delivery_audit"]),
    ):
        checks.append(dict(code=code,status="PASS" if ok else "FAIL"))
    for y in years:
        for row in y["checks"]:
            if row["status"]!="INSUFFICIENT_FIELDS":
                _check(checks,row["code"]+"_"+y["period_end"],row["actual"],row["recomputed"],
                       tolerance=max(1,.015*max(abs(row["actual"]),abs(row["recomputed"]))))
    s = audit["agent_synthesis"]
    _check(checks,"EXPECTED_NET_RETURN",s["net_ev"],s["gross"]-s["cost"])
    for row in valuation["projections"]:
        if valuation["method"]=="FCFF":
            expected = row["revenue"]*(row["operating_margin"]*(1-valuation["assumptions"]["tax_rate"])-row["reinvestment_ratio"])
            _check(checks,f"FCFF_{row['year']}",row["fcff"],expected)
