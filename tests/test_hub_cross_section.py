from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from test_hub_adaptive import asset
from test_rebuild_integration import hub_services as services  # noqa: F401

from finding_alphas.db import Jsonb
from finding_alphas.portfolio.hub_mandate import adjust, compare_peers, evidence
from finding_alphas.research import hub_transfer as shared
from finding_alphas.research.financial_hub_mapper import REQUIRED_CODES
from finding_alphas.research.hub_filings import reconcile
from finding_alphas.research.hub_inputs import collect_statements, verify_fiscal_window
from finding_alphas.research.hub_sectors import metrics, policy

STAMP = datetime(2027, 1, 1, tzinfo=timezone.utc)


def test_rollover_and_gaps():
    periods = [{"fiscalLabel": str(y), "periodEnd": f"{y}-09-30"} for y in range(2015, 2026)]
    lists = {"data.periods": {"kept": 11, "total": 18}}
    verify_fiscal_window(periods, lists, {}, STAMP)
    with pytest.raises(ValueError):
        verify_fiscal_window(periods, lists, {}, STAMP + timedelta(days=180))
    with pytest.raises(ValueError):
        verify_fiscal_window(periods, lists, {"toYear": 2025}, STAMP)
    periods[3]["fiscalLabel"] = "2019"
    with pytest.raises(ValueError):
        verify_fiscal_window(periods, lists, {}, STAMP)


def test_link_filings_on_all_components_and_do_not_backdate_amendments():
    sections = {k: {"data": {"data": {"data": {"periods": [{"filingIds": [1]}]}}}} for k in REQUIRED_CODES}
    sections["IS"]["data"]["data"]["data"]["periods"][0]["filingIds"].append(2)
    year = {"currency": "USD", "period_end": "2024-12-31", "fiscal_label": "2024", "published_on": None}
    doc = {
        "finDocumentId": 1,
        "periodEnd": "2024-12-31",
        "fiscalYear": 2024,
        "currency": "USD",
        "fiscalPeriod": "FY",
        "knownAt": "2025-02-01T10:00:00Z",
        "knownAtBasis": "accepted",
    }
    facts = {"basis": "as_reported", "documents": [doc]}
    reconcile([year], sections, facts, STAMP, "digest")
    assert year["published_on"] is None
    facts["documents"].append(doc | {"finDocumentId": 2, "knownAt": "2026-03-10T01:00:00Z"})
    reconcile([year], sections, facts, STAMP, "digest")
    assert year["published_on"] == "2026-03-10"
    with pytest.raises(ValueError):
        reconcile([year], sections, facts, STAMP - timedelta(days=365), "digest")


@pytest.mark.parametrize("changed", [False, True])
def test_clipped_rows_retry_as_one_window(tmp_path, changed):
    calls = []

    class Client:
        def call_tool(self, name, args):
            key = args["params"]["statement"]
            start = args["params"]["fromYear"]
            calls.append(start)
            end = "2024-12-31" if start != 2015 and changed else "2025-12-31"
            data = {"periods": [{"periodEnd": end}], "rows": [{"code": k} for k in REQUIRED_CODES[key]]}
            envelope = {"data": data}
            if start == 2015 and key == "IS":
                data["rows"].pop()
                envelope["_truncated"] = {"lists": {"data.rows": {"kept": 3}}}
            return {"structuredContent": {"data": envelope}}

    dossier = {"profile": {"classification": {"fhClassification": {"industry": {"code": "tech.chips"}}}}}
    refs = collect_statements(Client(), tmp_path, 1, dossier)
    import json
    from pathlib import Path

    assert calls == [2015] * 4 + [2020] * 4
    assert {json.loads(Path(r["path"]).read_bytes())["arguments"]["params"]["fromYear"] for r in refs} == {
        2015 if changed else 2020
    }


def test_sector_rules():
    broker = policy("financials.market_services", [{"code": "interest_income_net", "values": [5]}])
    assert broker["block"] and not policy("financials.market_services", [])["block"]
    assert policy("real_estate.residential_rental", [])["block"]
    years = [
        {"values": {"common_equity": 100, "assets": 500, "net_income": 10, "ebit": n, "revenue": 100}}
        for n in (20, 22, 80)
    ]
    assert metrics(policy("financials.banks", []), years) == {"ROE medio": 0.1, "Patrimonio / activo": 0.2}
    assert metrics(policy("energy.upstream_integrated", []), years)["Margen mediano (3 ejercicios)"] == 0.22


def test_sign_test_and_comparison():
    rows = [{"date": i, "value": 0.001} for i in range(505)]
    assert evidence(rows + [rows[-1]], 0)["p"] is None
    rows[-1]["value"] = -0.95
    result = evidence(rows, 0)
    assert result["p"] < 0.05 and result["compounded"] < 0
    tests = {str(i): {"p": -1.0} for i in range(4)}
    adjust(tests)
    assert all(not t["passed"] for t in tests.values())
    assets = [
        {"isin": isin, "company": {}, "filter_trace": {"dates": list(range(505))}, "risk_points": rows}
        for isin in tests
    ]
    compare_peers(assets, tests, 0.001)
    assert tests["0"]["relative"]["adjusted"] == 1
    assets[-1]["filter_trace"]["dates"] = list(range(1, 506))
    compare_peers(assets, tests, 0.001)
    assert tests["0"]["relative"]["p"] is None


def series():
    return [
        {
            "listing": str(i),
            "isin": str(i),
            "currency": "EUR",
            "sector": str(i % 2),
            "trace": asset(i, 1100, vol=0.01)["filter_trace"],
        }
        for i in range(6)
    ]


def test_temporal_cut_and_freeze():
    items = series()
    packet = shared.pretrain(items)
    summary = packet["report"]
    assert (
        summary["validation_through"] < summary["cut"]
        and summary["train"] + summary["test"] < summary["examples"]
    )
    assert set(summary["rmse"]) == {"mean", "global", "sector", "listing"}
    assert summary["weight"] == 0 and summary["sectors"] == 2
    rows = summary["outputs"]
    point = shared.samples(items[0])[1]
    with pytest.raises(ValueError):
        shared.predict(packet["model"], point | {"origin": "1990-01-01"})
    day = (datetime.fromisoformat(point["origin"]) + timedelta(days=1)).date().isoformat()
    shared.follow(rows, items, [], day)
    old = deepcopy(rows)
    rows[0]["predictions"]["listing"]["return"] = 10
    shared.follow(rows, items, old, day)
    assert rows[0]["pending"] == old[0]["pending"] and rows[0]["pending"]["estimate"] != 10


def test_scheduler_integrity_and_diagnosis(services, monkeypatch):  # noqa: F811
    client, svc = services
    svc.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    svc.scheduler.tick()
    svc.scheduler.tick()
    assert len(svc.db.all("SELECT 1 FROM job WHERE kind='hub_transfer'")) == 1
    identifier = uuid4()
    svc.db.execute(
        """INSERT INTO job(priority,id,key,kind,payload,state,result) VALUES(0,%s,'hub-old','research',%s,'DONE',%s)""",
        (
            identifier,
            Jsonb({"automatic": True, "symbol": "ABC"}),
            Jsonb({"status": "PRICE_ONLY", "reason": "truncado dentro de la ventana"}),
        ),
    )
    items = series()
    for i, item in enumerate(items):
        item.update(
            source=str(identifier if not i else uuid4()),
            symbol="ABC" if not i else str(i),
            partial=True,
            recovered=True,
            review={},
        )
    monkeypatch.setattr(shared, "panel", lambda db: (items, []))
    assert shared.run(svc.db)["status"] == "SHADOW"
    assert client.get("/api/brain/transfer").json()["weight"] == 0
    first = client.get("/api/brain/failures?q=abc").json()["rows"][0]
    assert first["stage"] == "Lectura recuperada" and first["current"]
    svc.scheduler.tick()
    svc.scheduler.tick()
    assert len(svc.db.all("SELECT 1 FROM job WHERE payload->>'gap'='CALENDARIO'")) == 1
    svc.db.execute("UPDATE app_config SET value=value-'model' WHERE key=%s", (shared.KEY,))
    assert shared.report(svc.db)["error"]


@pytest.mark.parametrize("total", [None, -0.1, 0, float("nan")])
def test_pending_buy_requires_positive_compounded_return(total):
    from test_hub_adaptive import review

    from finding_alphas.portfolio.hub_adaptive import settle
    from finding_alphas.portfolio.hub_simulation import empty_book

    book = empty_book(2500000)
    review(book, [asset()])
    proof = book["pending"]["0"]["significance"]
    if total is None:
        del proof["compounded"]
    else:
        proof["compounded"] = total
    later = asset(n=801)
    settle(book, {"0": later}, later["as_of"])
    assert not book["positions"] and book["events"][-1]["action"] == "CANCEL"
