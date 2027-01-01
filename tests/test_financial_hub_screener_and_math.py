from copy import deepcopy
from pathlib import Path

import pytest

from finding_alphas.research.financial_hub_pipeline import (
    agent_ensemble, capture_tool_call, causal_noise_filter, persist_capture,
    run_independent_models, verify_capture,
)
from finding_alphas.research.financial_hub_mapper import map_annual_statements
from finding_alphas.research.math_approval import review_snapshot
from finding_alphas.research.math_benchmarks import run_math_benchmarks
from finding_alphas.research.screener import screen_snapshots


class MCPFixture:
    def __init__(self, value):
        self.value = value

    def call_tool(self, name, arguments):
        return self.value


def approved_snapshot(capture):
    return {
        "id": "math-fixture", "symbol": "TEST", "name": "Test issuer",
        "data_source_policy": "FINANCIAL_HUB_MCP_ONLY",
        "financial_hub_mcp": {"captures": [capture]},
        "annual": [],
        "valuation": {
            "method": "FCFF", "price": 99.5, "upside": 8.95,
            "assumptions": {"shares": 10, "net_debt": 5, "non_common_claims": 0,
                            "comparison_price": 10},
            "projections": [{"year": 1, "fcff": 110, "present_value": 100}],
            "scenarios": {"BASE": {"discount_rate": .1, "ev": 1000, "terminal_pv": 900,
                                     "equity": 995, "price": 99.5, "terminal_share": .9}},
        },
        "pre_delivery_audit": {
            "thesis_review": {"status": "PASS", "evidence": ["bull and bear cases cross-checked"]},
            "subjectivity_review": {"status": "PASS", "evidence": ["assumptions bounded"]},
            "failure_review": {"status": "PASS", "evidence": ["stress cases evaluated"]},
            "independent_models": {name: {"status": "COMPLETED", "result": {"score": 1}}
                for name in ("quantitative", "heuristic", "stochastic", "probabilistic")},
            "agent_synthesis": {"status": "COMPLETED", "included_models":
                ["quantitative", "heuristic", "stochastic", "probabilistic"]},
        },
    }


def test_capture_round_trip_is_raw_and_hash_tampering_is_detected(tmp_path):
    raw = {"content": [{"type": "text", "text": "  raw MCP value  "}], "isError": False}
    packet = capture_tool_call(MCPFixture(raw), "get_financials", {"view": "statements"})
    assert packet["raw_result"] == raw
    reference = persist_capture(tmp_path, packet)
    assert verify_capture(reference)
    path = Path(reference["path"])
    packet_on_disk = __import__("json").loads(path.read_text(encoding="utf-8"))
    packet_on_disk["raw_result"]["content"][0]["text"] = "edited"
    path.write_text(__import__("json").dumps(packet_on_disk), encoding="utf-8")
    assert not verify_capture(reference)


def test_noise_filter_keeps_original_tail_and_independent_models_get_private_copies():
    points = [{"date": f"2026-01-{day:02d}", "value": value}
              for day, value in enumerate([10, 10, 10, 100, 11], 1)]
    filtered = causal_noise_filter(points, window=3)
    assert filtered["raw_points"] == points
    assert filtered["model_values"][3] == 10
    assert filtered["diagnostics"][3]["event_path_keeps_raw"]

    def mutate(view):
        view["model_values"][0] = -999
        return {"first": view["model_values"][0]}

    batch = run_independent_models(filtered, {"a": mutate, "b": lambda view: view["model_values"][0]})
    assert batch["outputs"]["a"]["result"]["first"] == -999
    assert batch["outputs"]["b"]["result"] == 10
    assert agent_ensemble(batch)["status"] == "REQUIRES_MATHEMATICAL_APPROVAL"


def test_math_cascade_recomputes_fcff_bridge_and_requires_all_reviews(tmp_path):
    packet = capture_tool_call(MCPFixture({"value": 10}), "get_financials", {})
    reference = persist_capture(tmp_path, packet)
    snapshot = approved_snapshot(reference)
    result = review_snapshot(snapshot)
    assert result["status"] == "APPROVED"
    assert result["delivery_allowed"]
    assert all(check["status"] == "PASS" for check in result["checks"])

    broken = deepcopy(snapshot)
    broken["valuation"]["scenarios"]["BASE"]["price"] = 100
    assert review_snapshot(broken)["status"] == "REJECTED"

    incomplete = deepcopy(snapshot)
    incomplete["pre_delivery_audit"]["failure_review"] = {"status": "PASS", "evidence": []}
    assert review_snapshot(incomplete)["delivery_allowed"] is False


def test_screener_refuses_non_hub_sources_and_displays_only_traced_line_items():
    capture = {"source": "financial-hub-mcp", "sha256": "fixture", "path": "fixture"}
    hub = {
        "id": "a", "symbol": "AAA", "name": "Alpha", "as_of": "2026-12-01T00:00:00+00:00",
        "data_source_policy": "FINANCIAL_HUB_MCP_ONLY", "financial_hub_mcp": {"captures": [capture]},
        "annual": [{"period_end": "2025-12-31", "published_on": "2026-02-01", "currency": "EUR",
            "values": {"revenue": 1250}, "balance": "PASS",
            "observations": {"revenue": {"source": "financial-hub-mcp", "tag": "Revenue", "value": 1250}}}],
    }
    legacy = deepcopy(hub) | {"symbol": "OLD", "data_source_policy": "LEGACY_HTTP"}
    rows = screen_snapshots([hub, legacy], metric="revenue", minimum=1000,
                            capture_verifier=lambda _: True)
    assert [row["symbol"] for row in rows] == ["AAA"]
    assert rows[0]["observation"]["tag"] == "Revenue"
    assert screen_snapshots([hub], metric="revenue", minimum=1300,
                            capture_verifier=lambda _: True) == []
    with pytest.raises(ValueError):
        screen_snapshots([hub], metric="revenue", minimum=2000, maximum=1000)


def test_internal_math_engines_pass_deterministic_reference_benchmarks():
    report = run_math_benchmarks()
    assert report["status"] == "PASS", report
    assert report["coverage_percent"] == 100
    assert all(row["status"] == "PASS" for row in report["checks"])


def test_financial_hub_statement_mapping_checks_identities_and_keeps_raw_values():
    codes = {
        "IS": {"total_revenue": 1000, "cost_of_goods": 400, "gross_profit": 600,
               "operating_income": 200, "pretax_income": 190, "income_tax": 38,
               "total_revenue_growth": .1},
        "BS": {"cash": 50, "total_assets": 500, "total_liabilities": 300,
               "total_equity": 200, "total_debt": 100, "shares_outstanding": 10},
        "CF": {"cash_f_operating_activities": 150, "capital_expenditures": 30,
               "free_cash_flow": 120},
        "ratios": {"gross_margin": .6, "roe": .2, "roic": .15, "interest_coverage": 4},
    }
    sections = {}
    for statement, values in codes.items():
        periods = [{"fiscalLabel":"2025","periodEnd":"2025-12-31",
                    "reportingCurrency":"EUR","valueCurrency":"EUR","filingIds":[1]}]
        rows = [{"code":code,"labelEn":code,"unit":"money" if code not in {"total_revenue_growth","gross_margin","roe","roic","interest_coverage","shares_outstanding"} else "fraction",
                 "values":[value],"origin":"sec_edgar"} for code,value in values.items()]
        sections[statement] = {"status":"AVAILABLE","capture":{"source":"financial-hub-mcp","sha256":statement},
            "data":{"dataset":"get_financials.statements","data":{"data":{"periods":periods,"rows":rows}}}}
    original = deepcopy(sections)
    mapped = map_annual_statements(sections)
    assert [row["status"] for row in mapped["checks"]] == ["PASS"]*3
    assert mapped["annual"][0]["values"]["revenue"] == 1000
    assert mapped["annual"][0]["values"]["free_cash_flow_reported"] == 120
    assert sections == original

    from datetime import datetime, timezone
    dated = deepcopy(sections)
    periods = [item["data"]["data"]["data"]["periods"][0] for item in dated.values()]
    for period in periods:
        period["publishedOn"]="2026-01-10"
    periods[1]["publishedOn"]="2026-01-14"
    assert map_annual_statements(dated)["annual"][0]["published_on"]=="2026-01-14"
    periods[1]["publishedOn"]="2026-01-14T01:00:00"
    with pytest.raises(ValueError,match="zona horaria"):
        map_annual_statements(dated)
    periods[1]["publishedOn"]="2026-01-14T01:00:00+02:00"
    stamp=datetime(2026,1,13,23,1,tzinfo=timezone.utc)
    assert map_annual_statements(dated,as_of=stamp)["annual"][0]["published_on"]=="2026-01-13"
    del periods[2]["publishedOn"]
    assert not map_annual_statements(dated)["point_in_time_dates_complete"]
    with pytest.raises(ValueError,match="fuera de fecha"):
        map_annual_statements(dated,as_of=datetime(2026,1,13,tzinfo=timezone.utc))

    limited = deepcopy(sections)
    limited["ratios"]["data"]["data"]["data"]["rows"].pop()
    with pytest.raises(ValueError,match="interest_coverage"):
        map_annual_statements(limited)
    recovered = map_annual_statements(limited,capital_budget=True)
    assert "provider_interest_coverage" not in recovered["annual"][0]["values"]
    limited["BS"]["data"]["data"]["data"]["rows"].pop()
    with pytest.raises(ValueError,match="shares_outstanding"):
        map_annual_statements(limited,capital_budget=True)

    sections["BS"]["data"]["data"]["data"]["rows"][1]["values"][0] = 550
    rejected = map_annual_statements(sections)
    assert rejected["status"] == "REJECTED"
    assert rejected["failed_checks"][0]["code"] == "BALANCE_SHEET"
