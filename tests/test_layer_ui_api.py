"""UI and API use the same result contract; no network dependency."""
from pathlib import Path
from fastapi.testclient import TestClient
from api.app import create_app


def test_api_analysis_and_export_endpoints():
    with TestClient(create_app()) as client:
        payload = {"demo": True, "config": {"simulations": 100}}
        response = client.post("/api/v1/analysis", json=payload)
        assert response.status_code == 200
        assert response.json()["schema_version"] == "las-1.0"
        assert len(response.json()["nodes"]) == 10
        invalid = client.post("/api/v1/analysis", json={"bad": True})
        assert invalid.status_code == 422
        pdf = client.post("/api/v1/analysis/pdf", json=payload)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_streamlit_integrated_equity_tabs_and_manual_run():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"), default_timeout=45).run()
    app.radio(key="equity_input_mode").set_value("Manual").run()
    assert not app.exception
    next(b for b in app.button if b.label == "Ejecutar análisis manual").click().run()
    assert not app.exception
    assert len(app.tabs) == 5
    assert app.session_state["company_analysis"]["mode"] == "research"
    assert len(app.session_state["company_analysis"]["layers"]) == 9


def test_streamlit_financial_lab():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"dashboard"/"app.py"), default_timeout=45).run()
    app.sidebar.radio[0].set_value("Otros instrumentos").run()
    assert not app.exception
