from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from finding_alphas.db import now
from finding_alphas.research.service import RESEARCH_VERSION
from .mandate import REGION_LIMITS, STYLE_LIMITS
from .liquidity import MIN_DAILY_TURNOVER_EUR
from .valuation_checks import anomalous_valuation
from finding_alphas.research.security import snapshot_security


POLICY_VERSION = "PAPER_RESEARCH_6"
TRADE_DISCIPLINE_VERSION = "trade-discipline-1"
DEFAULT_FILTERS = {
    "min_cap_eur": 50_000_000,
    "min_observed_coverage": .45,
    "min_roiic_5y": .05,
    "min_fcf_conversion": 1.0,
    "min_cfo_margin": .02,
    "min_operating_margin": .03,
    "max_price_earnings": 18,
    "min_passed_criteria": 3,
    "max_model_fragility": .65,
    "max_mc_rejection": .05,
    "min_business_coverage": .15,
    "value_min_margin_of_safety": .30,
    "min_daily_turnover_eur": MIN_DAILY_TURNOVER_EUR,
}
EUROPE = set("AT BE CH CZ DE DK ES FI FR GB GR IE IS IT LU NL NO PL PT SE".split())
EMERGING = set("AR BR CN HK ID IN KR MX MY SG TH TR TW ZA".split())
RULE_METRICS = {
    "cap_eur": "market_cap_eur", "observed_coverage": "coverage", "business_coverage": "coverage",
    "mc_rejection": "rejected", "model_fragility": "below_market", "annual_volatility": "annualized_volatility",
}
STRATEGIES = {
    "VALUE": {"min_margin_of_safety":.30},
    "SMALL_MID": {"min_cap_eur":100_000_000,"max_cap_eur":10_000_000_000,
                  "min_daily_turnover_eur":500_000,"min_cfo_margin":.05,"min_operating_margin":.04,
                  "min_upside":.15,"min_free_cash_flow":1,"max_price_earnings":30},
    "LARGE_DIP": {"min_cap_eur":10_000_000_000,"min_peak_to_last":.18,"max_peak_to_last":.55,
                  "min_daily_turnover_eur":3_000_000,"min_operating_margin":.05,"min_upside":.12,
                  "min_free_cash_flow":1,"max_price_earnings":35},
}


def region_of(country):
    if country == "US":
        return "USA"
    if country in EUROPE:
        return "EUROPE"
    if country in EMERGING:
        return "EMERGING"
    return None


def _evaluate_style(snapshot, filters, strategy, *, clock=now, gates=()):
    reasons, checks = [], []
    control = snapshot["controls"]
    valuation = snapshot["valuation"]
    metrics = snapshot["metrics"]
    base = DEFAULT_FILTERS | filters
    universal = {k:base[k] for k in ("min_observed_coverage","min_business_coverage","min_passed_criteria",
                                     "max_model_fragility","max_mc_rejection")}
    universal |= {k:filters[k] for k in ("sectors","countries") if k in filters}
    value_min = base["value_min_margin_of_safety"]
    if strategy=="VALUE":
        config = base | {"min_margin_of_safety":max(value_min,base.get("min_margin_of_safety") or 0)}
    else:
        config = universal | STRATEGIES[strategy]
    # An imported filter may strengthen, but cannot waive, the execution floor.
    config["min_daily_turnover_eur"] = max(MIN_DAILY_TURNOVER_EUR,
                                           config.get("min_daily_turnover_eur") or 0)
    financial = valuation.get("method")=="RESIDUAL_INCOME"
    if financial:
        # Operating cash flows and industrial reinvestment are not bank/insurance screens.
        industrial = {"min_roiic_5y","min_fcf_conversion","min_cfo_margin","min_operating_margin","min_free_cash_flow"}
        config = {k:v for k,v in config.items() if k not in industrial}
        config |= {"min_roe":.08,"min_net_income":1,"max_price_book":2.0}
    from .adaptive_policy import contextual_thresholds
    config,adaptation=contextual_thresholds(snapshot,strategy,config,filters)
    facts = metrics | control | snapshot["risks"] | (valuation.get("uncertainty") or {}) | snapshot.get("signals",{})
    facts["upside"] = valuation.get("upside")
    scenario = valuation.get("scenarios", {}).get("BASE", {})
    facts["terminal_ev_share"] = scenario.get("terminal_share")
    for name, threshold in sorted(config.items()):
        if threshold is None or name in {"min_passed_criteria", "value_min_margin_of_safety","adaptive_thresholds","adaptive_bounds"}:
            continue
        if name in {"sectors", "countries"}:
            field = "sector" if name == "sectors" else "country"
            if threshold and str(snapshot.get(field)).casefold() not in {str(x).casefold() for x in threshold}:
                reasons.append({"code":name.upper(),"state":"FAIL","actual":snapshot.get(field),"required":threshold})
            continue
        boundary, _, label = name.partition("_")
        if boundary not in {"min", "max"}:
            reasons.append({"code":name.upper(),"state":"UNSUPPORTED_POLICY"})
            continue
        value = facts.get(RULE_METRICS.get(label, label))
        passed = value is not None and (value >= threshold if boundary=="min" else value <= threshold)
        status = "PASS" if passed else "MISSING" if value is None else "FAIL"
        checks.append(dict(code=name.upper(), state=status, actual=value, required=threshold))
    reasons.extend(row for row in checks if row["state"] != "PASS")
    reasons.extend(dict(code=code,state="FAIL") for code in adaptation["value_trap"]["vetoes"])
    evidence_checks = [c for c in checks if c["code"] not in
                       {"MIN_CAP_EUR","MAX_CAP_EUR","MIN_BUSINESS_COVERAGE","MIN_OBSERVED_COVERAGE"}]
    documented = sum(c["state"]=="PASS" for c in evidence_checks)
    measured = sum(c["state"] != "MISSING" for c in evidence_checks)
    age = control.get("fiscal_age_days")
    risk = snapshot["risks"]
    uncertainty = valuation.get("uncertainty") or {}
    for condition, code, invalid in [
        (snapshot_security(snapshot)["common_equity_model_allowed"], "SECURITY_CLAIM_COMPATIBILITY", "FAIL"),
        (not str(snapshot.get("version", "")).startswith("research-") or snapshot["version"]==RESEARCH_VERSION,
         "MODEL_VERSION_REQUIRES_REFRESH", "MISSING"),
        (not snapshot.get("information_audit", {}).get("blocking"), "INFORMATION_INTEGRITY", "FAIL"),
        *gates,
        (snapshot.get("research_scope", {}).get("asset_type", "EQUITY")=="EQUITY", "ASSET_MODEL_COMPATIBILITY", "FAIL"),
        (valuation.get("status")=="COMPLETE", "VALUATION_INCOMPLETE", "MISSING"),
        (not anomalous_valuation(snapshot), "VALUATION_REQUIRES_RECONCILIATION", "FAIL"),
        (control.get("execution_quote_available",True), "EXECUTION_QUOTE", "MISSING"),
        ((valuation.get("upside") or 0)>0, "POSITIVE_UPSIDE", "FAIL"),
        (risk.get("status")=="COMPLETE", "HISTORICAL_RISK", "MISSING"),
        (control.get("balance")=="PASS", "BALANCE_CONTROL", control.get("balance")),
        (not control.get("conflicting_fields"), "SOURCE_DISAGREEMENT", "CONFLICT"),
        (age is not None and 0<=age<=550, "REPORT_FRESHNESS", "MISSING" if age is None else "FAIL"),
        (control.get("share_basis")=="ACCIONES ACTUALES", "ISSUER_SHARE_COUNT", "MISSING"),
        (control.get("sector_identified"), "SECTOR_CLASSIFICATION", "MISSING"),
        (financial or control.get("working_capital_observed"), "FCFF_WORKING_CAPITAL", "MISSING"),
        (bool(uncertainty) and uncertainty.get("numerical_median_dispersion",uncertainty.get("median_dispersion",float("inf")))<=.10,
         "MONTE_CARLO_STABILITY", "FAIL" if uncertainty else "MISSING"),
        (documented>=config["min_passed_criteria"], "DOCUMENTED_CRITERIA", "FAIL"),
        (bool(measured) and documented/measured>=.70, "CRITERIA_CONSISTENCY", "FAIL"),
        (timedelta(0)<=clock()-datetime.fromisoformat(snapshot["as_of"])<=timedelta(hours=24), "ANALYSIS_FRESHNESS", "FAIL"),
        (bool(region_of(snapshot.get("country"))), "REGION_RULE", "MISSING"),
    ]:
        if not condition:
            reasons.append(dict(code=code,state=invalid))
    style = "LARGE" if strategy=="LARGE_DIP" else strategy
    return dict(eligible=not reasons, reasons=reasons, checks=checks, region=region_of(snapshot.get("country")),
                style=style, strategy=strategy, version=POLICY_VERSION, documented=documented,adaptation=adaptation,
                cap_bounds={"min":config.get("min_cap_eur"),"max":config.get("max_cap_eur")},
                qualitative_pending=["Macro", "Sector", "Empresa", "Microestructura", "Temática", "Noticias"])


def evaluate_live(snapshot,filters,*,clock=now,offline_replay=False):
    """Mandatory before any live paper decision, including legacy or untagged inputs."""
    return evaluate(snapshot,filters,clock=clock,live=not offline_replay)


def evaluate(snapshot,filters,*,clock=now,live=False):
    """Style comparison for offline replays. All sourced snapshots also require live gates."""
    gates = ()
    if live or "data_source_policy" in snapshot or "hub_parameters" in snapshot:
        from finding_alphas.research.math_approval import review_snapshot
        from finding_alphas.research.hub_committee import positive_ev
        gates = ((positive_ev(snapshot), "POSITIVE_STRESSED_NET_EV", "FAIL"),
                 (review_snapshot(snapshot)["delivery_allowed"], "MATHEMATICAL_APPROVAL", "FAIL"))
    candidates = [_evaluate_style(snapshot,filters,strategy,clock=clock,gates=gates) for strategy in STRATEGIES]
    winner = next((row for row in candidates if row["eligible"]),None)
    closest = winner or min(candidates,key=lambda row:len(row["reasons"]))
    return closest | {"strategies":candidates}


def entry_price_ceiling(snapshot, decision):
    """Translate the selected strategy's effective valuation hurdles to the listing currency."""
    try:
        original = Decimal(str(snapshot["quote"]["price"]))
        value = original * (1 + Decimal(str(snapshot["valuation"]["upside"])))
        if not original.is_finite() or not value.is_finite() or min(original, value) <= 0:
            return None
        limits = [value]
        for check in decision.get("checks", ()):
            code = check["code"]
            if code not in {"MIN_UPSIDE", "MIN_MARGIN_OF_SAFETY"}:
                continue
            required = Decimal(str(check["required"]))
            limits.append(value / (1 + required) if code == "MIN_UPSIDE" else value * (1 - required))
        maximum = min(limits)
        if not maximum.is_finite() or maximum <= 0:
            return None
        return dict(currency=snapshot["quote"]["currency"], fair_value=str(value),
                    maximum_price=str(maximum), thesis_id=str(snapshot.get("id") or ""))
    except (KeyError, TypeError, InvalidOperation, ZeroDivisionError):
        return None


def entry_price_proof(ceiling, mark, *, total_cents=None, units=None):
    if ceiling is None:
        return dict(allowed=False, reason="ENTRY_PRICE_UNVERIFIED")
    try:
        quote = mark["quote"]
        quoted = Decimal(str(quote["price"]))
        unit = Decimal(str(mark["unit_eur"]))
        if (quote.get("currency", ceiling["currency"]) != ceiling["currency"] or
                not quoted.is_finite() or not unit.is_finite() or min(quoted, unit) <= 0):
            return ceiling | dict(allowed=False, reason="ENTRY_PRICE_UNVERIFIED")
        # The observed EUR-to-quote ratio also handles listings quoted in pence.
        effective = quoted if total_cents is None else Decimal(total_cents) * quoted / (100 * units * unit)
        headroom = Decimal(ceiling["maximum_price"]) - effective
        allowed = headroom >= 0 and effective < Decimal(ceiling["fair_value"])
        return ceiling | dict(allowed=allowed, reason=None if allowed else "ENTRY_PRICE_ABOVE_CEILING",
                              effective_price=str(effective), remaining_headroom=str(headroom),
                              includes_execution_costs=total_cents is not None, alternative="KEEP_CASH")
    except (KeyError, TypeError, InvalidOperation, ZeroDivisionError):
        return ceiling | dict(allowed=False, reason="ENTRY_PRICE_UNVERIFIED")
