"""Report provenance, missing quotes and switching between completed analyses."""
from pathlib import Path
from dataclasses import asdict
from io import BytesIO
import math

import openpyxl
import pytest
from fastapi.testclient import TestClient
from api.app import create_app
from data.warrant_service import analyze_warrant
from financial_core.warrants import WarrantContract
from reports.warrant_workbook import build_warrant_workbook


@pytest.mark.parametrize("style", ["european", "american"])
def test_warrant_export_contains_exact_contract_inputs_and_position_pnl(style):
    contract = WarrantContract(100., .75, 10., kind="put", exercise_style=style, isin="TEST", terms_source="Manual dated example")
    analysis = analyze_warrant(contract, spot=103., volatility=.3, zero_rate=.02, dividend_yield=.01, bid=.4, ask=.6, quantity=250)
    content = build_warrant_workbook(analysis)
    values = openpyxl.load_workbook(BytesIO(content), data_only=True)
    formulas = openpyxl.load_workbook(BytesIO(content), data_only=False)
    assert values.sheetnames == ["Resumen", "Escenarios", "Inputs"]
    assert values["Inputs"]["B7"].value == 103.
    assert values["Inputs"]["B13"].value == 250
    assert values["Inputs"]["B18"].value == style
    assert values["Resumen"]["B7"].value == pytest.approx(analysis["result"]["theoretical_price"])
    assert values["Resumen"]["B19"].value == pytest.approx(analysis["result"]["theoretical_price"]*250)
    assert values["Resumen"]["B20"].value == "SNAPSHOT ORIGINAL"
    for nr, scenario in enumerate(analysis["result"]["scenarios"], 7):
        assert values["Escenarios"][f"C{nr}"].value == pytest.approx((scenario["theoretical_price"]-.6)*250)
        payoff = max(100-scenario["spot"], 0)/10
        assert values["Escenarios"][f"E{nr}"].value == pytest.approx((payoff-.6)*250)
        assert formulas["Escenarios"][f"C{nr}"].data_type == "f"


def test_missing_quote_stays_unavailable_in_report():
    analysis = analyze_warrant(WarrantContract(100., 1., 10.), spot=100., volatility=.2)
    wb = openpyxl.load_workbook(BytesIO(build_warrant_workbook(analysis)), data_only=True)
    assert wb["Resumen"]["B10"].value == "N/D"
    assert wb["Resumen"]["B16"].value == "N/D"
    assert wb["Escenarios"]["C7"].value == "N/D"
    assert wb["Resumen"]["B14"].value == "N/D"


def test_purchase_break_even_uses_ask_instead_of_mid():
    analysis = analyze_warrant(WarrantContract(100., 1., 10.), spot=100., volatility=.2, bid=.8, ask=1.)
    assert analysis["result"]["entry_break_even_underlying"] == pytest.approx(110.)
    assert analysis["result"]["expiry_break_even_underlying"] == pytest.approx(109.)


def test_warrant_service_can_replay_saved_inputs_and_rejects_nonfinite():
    contract = WarrantContract(100., 1., 10.)
    analysis = analyze_warrant(contract, spot=100., volatility=.2, quantity=20)
    replay = analyze_warrant(WarrantContract(**analysis["contract"]), **analysis["inputs"])
    assert replay["result"] == analysis["result"]
    with pytest.raises(ValueError, match="finitos"):
        analyze_warrant(contract, spot=100., volatility=math.nan)


def test_warrant_api_excel_and_json_use_complete_envelope():
    payload = dict(contract=asdict(WarrantContract(100., 1., 10.)), spot=100., volatility=.2, bid=.7, ask=.9, quantity=20)
    with TestClient(create_app()) as client:
        json_result = client.post("/api/v1/research/warrant", json=payload)
        assert json_result.status_code == 200
        assert json_result.json()["inputs"]["quantity"] == 20
        response = client.post("/api/v1/research/warrant/excel", json=payload)
        assert response.status_code == 200
        wb = openpyxl.load_workbook(BytesIO(response.content), data_only=True)
        assert wb["Resumen"]["B7"].value == pytest.approx(json_result.json()["result"]["theoretical_price"])
        assert client.post("/api/v1/research/warrant/excel", json=dict(payload, contract=dict(payload["contract"], product_type="turbo"))).status_code == 422


def test_workspace_history_restores_equity_after_warrant_and_exposes_downloads():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"), default_timeout=45).run()
    app.radio(key="equity_input_mode").set_value("Demo ilustrativa").run()
    next(b for b in app.button if b.label == "Abrir demo de las nueve capas").click().run()
    assert not app.exception
    assert len(app.get("download_button")) == 2
    app.sidebar.radio[0].set_value("Warrants").run()
    next(b for b in app.button if b.label == "Calcular warrant y escenarios").click().run()
    assert not app.exception
    assert len(app.get("download_button")) == 2
    assert app.session_state["analysis_history"][0]["kind"] == "Warrants"
    next(s for s in app.sidebar.selectbox if s.label == "Volver a un análisis").select_index(1).run()
    next(b for b in app.button if b.label == "Abrir análisis guardado").click().run()
    assert not app.exception
    assert app.sidebar.radio[0].value == "Acciones"
    assert app.session_state["company_analysis"]["ticker"] == "DEMO"


def test_warrant_without_bid_ask_is_usable_and_capability_inventory_is_accessible():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"), default_timeout=45).run()
    app.sidebar.radio[0].set_value("Warrants").run()
    next(c for c in app.checkbox if c.label == "Dispongo de bid y ask del warrant").uncheck()
    next(b for b in app.button if b.label == "Calcular warrant y escenarios").click().run()
    assert not app.exception
    assert app.session_state["warrant_analysis"]["result"]["maximum_long_loss"] is None
    app.sidebar.radio[0].set_value("Funciones y límites").run()
    assert not app.exception
    assert any(t.value == "Funciones y límites" for t in app.title)


def test_equity_analyst_revision_recalculates_and_preserves_original_snapshot():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"), default_timeout=45).run()
    app.radio(key="equity_input_mode").set_value("Manual").run()
    next(b for b in app.button if b.label == "Ejecutar análisis manual").click().run()
    original = app.session_state["company_analysis"]
    next(n for n in app.number_input if n.label == "g terminal revisado (%)").set_value(1.)
    next(b for b in app.button if b.label == "Recalcular con estas previsiones").click().run()
    assert not app.exception
    revised = app.session_state["company_analysis"]
    assert revised["snapshot"]["assumptions"]["g_terminal"] == .01
    assert revised["layers"]["2"]["metrics"]["base_price"] < original["layers"]["2"]["metrics"]["base_price"]
    assert revised["observed_at"] == original["observed_at"]
    assert original["snapshot"]["assumptions"]["g_terminal"] == .02
    assert len(app.session_state["analysis_history"]) == 2


def test_warrant_underlying_quote_does_not_follow_a_different_ticker(monkeypatch):
    from datetime import datetime, timezone
    from data.fetcher import DataFetcher, FetchResult
    from streamlit.testing.v1 import AppTest
    def fetch(self, ticker):
        return FetchResult(ticker, dict(price=123., currency="EUR"), "OK", .8, datetime.now(timezone.utc).isoformat())
    monkeypatch.setattr(DataFetcher, "fetch", fetch)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"), default_timeout=45).run()
    app.sidebar.radio[0].set_value("Warrants").run()
    next(b for b in app.button if b.label == "Consultar subyacente").click().run()
    assert not app.exception
    assert next(n for n in app.number_input if n.label == "Spot del subyacente").value == 123.
    next(t for t in app.text_input if t.label == "Ticker del subyacente").set_value("NEW.MC").run()
    assert next(n for n in app.number_input if n.label == "Spot del subyacente").value == 10.
    next(b for b in app.button if b.label == "Calcular warrant y escenarios").click().run()
    assert not app.exception
    assert app.session_state["warrant_analysis"]["underlying_observation"] == {}
    assert app.session_state["warrant_analysis"]["underlying_ticker"] == "NEW.MC"
