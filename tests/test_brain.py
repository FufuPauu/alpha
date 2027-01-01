from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
from math import prod
from uuid import uuid4
from zipfile import ZipFile

import pytest
import xlsxwriter
from reportlab.pdfgen.canvas import Canvas
from test_hub_adaptive import asset
from test_rebuild_integration import hub_services as services

from finding_alphas.db import Jsonb, now
from finding_alphas.research.hub_brain import advance, history, score
from finding_alphas.research.hub_memory import compare, facts, parse, verified_feature
from finding_alphas.research.hub_validation import replay
from finding_alphas.research.service import RESEARCH_VERSION, canonical

CSV = b"ventas;2024-12-31;EUR;M;100\nbeneficio neto;2024-12-31;EUR;M;5"
STAMP = date(2025, 2, 1)


def test_readers_and_unit_handling():
    values = facts(parse(CSV, "a.csv"), STAMP)
    assert [r["value"] for r in values] == [1e8, 5e6]
    data = BytesIO()
    workbook = xlsxwriter.Workbook(data, {"in_memory": True})
    sheet = workbook.add_worksheet()
    sheet.write_row(0, 0, ["ventas", "2024-12-31", "EUR", "M", 100])
    sheet.write_formula(1, 0, "=1+1")
    workbook.close()
    body = parse(data.getvalue(), "a.xlsx")
    assert facts(body, STAMP)[0]["value"] == 1e8 and "omitida" in body
    data = BytesIO()
    pdf = Canvas(data)
    pdf.drawString(10, 100, "Lectura de riesgo")
    pdf.save()
    assert "Lectura de riesgo" in parse(data.getvalue(), "a.pdf")
    for kind, name in [("docx", "word/document.xml"), ("pptx", "ppt/slides/slide1.xml")]:
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr(name, '<doc xmlns="urn:foo"><p><r><t>Prueba</t></r></p></doc>')
        assert "Prueba" in parse(data.getvalue(), "a." + kind)


@pytest.mark.parametrize(
    "filename,raw",
    [("a.xlsm", CSV), ("../a.txt", CSV), ("a.txt", b"\0"), ("a.pdf", b"nada"), ("a.txt", b"x" * 600001)],
    ids=["macro", "path", "binary", "pdf", "size"],
)
def test_bad_files(filename, raw):
    with pytest.raises(ValueError):
        parse(raw, filename)


def test_invalid_or_inconsistent_facts_are_not_evidence():
    s = dict(reporting_currency="EUR", annual=[dict(period_end="2024-12-31", values=dict(revenue=1e8))])
    data = "texto · ventas | 2024-12-31 | EUR | M | 100"
    for txt, expected in [
        (data, "Coincide"),
        (data.replace("100", "110"), "Contradicción"),
        (data.replace("EUR", "GBP"), "Divisa distinta"),
        (data.replace("2024", "2026"), "Inválido"),
        (data.replace("100", "100,0"), "Inválido"),
    ]:
        assert compare(facts(txt, STAMP), s)[0]["status"] == expected


def test_document_memory_end_to_end(services):
    client, svc = services
    s = asset()
    s.update(
        version=RESEARCH_VERSION,
        isin="US0378331005",
        research_scope=dict(sector_key="TECH"),
        annual=[dict(period_end="2024-12-31", values=dict(revenue=1e8, net_income=5e6))],
    )
    svc.db.execute(
        "INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,%s,now(),%s,%s)",
        (uuid4(), s["symbol"], Jsonb(s), sha256(canonical(s).encode()).hexdigest()),
    )
    svc.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    url = "/api/brain/documents"

    def send(data):
        return client.post(
            url,
            params=dict(filename="prueba.csv", published=STAMP.isoformat(), symbol=s["symbol"]),
            content=data,
            headers={"Content-Type": "application/octet-stream"},
        )

    assert send(b"ISIN: US5949181045\n" + CSV).status_code == 422
    first = send(CSV).json()
    assert first["queued"] and not send(CSV).json()["added"]
    path = url + "/" + first["digest"]
    assert client.get(path).json()["facts"][0]["status"] == "Coincide"
    assert len(client.get(url + "?q=ventas").json()) == 1
    assert client.get("/api/brain").json()["companies"][0]["symbol"] == s["symbol"]
    with svc.db.transaction() as conn:
        assert verified_feature(conn, s, now() - timedelta(days=1)) is None
        assert verified_feature(conn, s, now() + timedelta(seconds=1))["margin"] == 0.05
    assert send(CSV.replace(b"100", b"120")).status_code == 200
    with svc.db.transaction() as conn:
        assert verified_feature(conn, s, now() + timedelta(seconds=1)) is None
    assert not svc.db.one("SELECT 1 FROM app_config WHERE key='hub_forward_book'")
    assert client.delete(path).status_code == 200 and client.get(path).status_code == 404


def test_prospective_clock_and_rollback():
    def run(state, n):
        s = asset(n=n)
        d = dict(online=dict(estimate=0.02, through=s["as_of"]), synthesis=dict(gross=0.04), action="WAIT")
        return advance(
            state, s, d, dict(margin=0.15), (date.fromisoformat(s["as_of"]) + timedelta(days=1)).isoformat()
        )

    frozen = run({}, 800)
    assert run(frozen, 864) is frozen
    update = run(frozen, 865)
    (result,) = update["results"]
    assert result["predictions"] == frozen["pending"]["predictions"]
    assert result["observed"] == pytest.approx(
        prod(1 + p["value"] for p in asset(n=865)["filter_trace"]["raw_points"][-63:]) - 1
    )
    assert update["pending"]["slope"] != 0
    assert run(update, 865) is update
    wins = [dict(loss=dict(online=0.01, candidate=0.001))] * 12
    assert score(wins, "candidate")["eligible"]
    assert not score(wins + [dict(loss=dict(online=0, candidate=0.5))], "candidate")["eligible"]


def test_matrix_and_empty_history():
    a = dict(models={}, recent={}, at="", series=[])
    assert history(a)["matrix"]["online"]["committee"] is None
    a["series"].append(dict(listing=1, symbol="X", partial=True, blocks=replay(asset()["filter_trace"])))
    m = history(a)["matrix"]
    assert m["online"]["online"] == pytest.approx(1)
    assert m["committee"]["online"] == pytest.approx(m["online"]["committee"])


def test_gaps_bounded_and_pause(services):
    client, svc = services
    svc.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    for i in range(5):
        svc.db.execute(
            """INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash)
            VALUES(%s,%s,now()-interval '2 days',%s,'test')""",
            (uuid4(), "X" + str(i), Jsonb(dict(version=RESEARCH_VERSION))),
        )
    svc.db.execute("""INSERT INTO app_config(key,value) VALUES('hub_autonomy','{"active":false}')""")
    svc.scheduler.tick()
    assert not client.get("/api/brain").json()["gaps"]
    svc.db.execute("DELETE FROM app_config WHERE key='hub_autonomy'")
    svc.scheduler.tick()
    svc.scheduler.tick()
    assert len(client.get("/api/brain").json()["gaps"]) == 2
