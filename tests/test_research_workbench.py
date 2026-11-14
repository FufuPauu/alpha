"""Integration of versioned valuations, FX and source-backed context."""
from copy import deepcopy
from fastapi.testclient import TestClient
import pytest
from api.app import create_app
from config.valuation import ValuationConfig
from valuation.demo import demo_context
from valuation.pipeline import analyze


def test_legacy_snapshot_is_preserved_but_not_exported_as_current_model(monkeypatch,tmp_path):
    import api.desktop as desk
    monkeypatch.setattr(desk,"CACHE",tmp_path)
    result=analyze(demo_context(ValuationConfig(simulations=100)))
    assert result["math_model_version"]=="fcff-v4-normalized-terminal"
    result["layers"]["2"]["metrics"]["scenarios"]["base"].pop("terminal_fcff")
    old_target=result["final"]["target_price"]
    identifier=desk.persist(result,"equity")
    with TestClient(create_app()) as client:
        view=client.get(f"/desk/analyses/{identifier}").json()
        assert view["legacy_calculation"] and view["final"]["target_price"] is None
        assert set(view["downloads"])=={"excel","json","appendix"}
        assert client.get(f"/desk/analyses/{identifier}/pdf").status_code==409
        assert client.get(f"/desk/analyses/{identifier}/json").json()["final"]["target_price"]==old_target
        assert client.get(f"/desk/analyses/{identifier}/excel").content.startswith(b"PK")


def test_ecb_cross_rate_units_and_stale_rejection(monkeypatch):
    from data.free_sources import PublicDataClient
    from datetime import datetime,timezone
    today=datetime.now(timezone.utc).date().isoformat()
    monkeypatch.setattr(PublicDataClient,"fx_eur",lambda self,c:dict(currency_per_eur=2. if c=="USD" else 1.5,date=today,source="fixture"))
    with TestClient(create_app()) as client:
        r=client.get("/desk/derivatives/fx?underlying_currency=USD&settlement_currency=EUR")
        assert r.status_code==200 and r.json()["rate"]==.5
        r=client.get("/desk/derivatives/fx?underlying_currency=USD&settlement_currency=GBP")
        assert r.status_code==200 and r.json()["rate"]==.75
        monkeypatch.setattr(PublicDataClient,"fx_eur",lambda self,c:dict(currency_per_eur=2.,date="2020-01-01",source="fixture"))
        assert client.get("/desk/derivatives/fx?underlying_currency=USD&settlement_currency=EUR").status_code==422


def test_macro_cpi_uses_calendar_year_and_rejects_future_observations(monkeypatch):
    import data.research_context as context
    from datetime import datetime,timezone
    year=datetime.now(timezone.utc).year
    text=f"observation_date,CPIAUCSL\n{year-1}-01-01,100\n{year}-01-01,105\n{year+1}-01-01,500\n"
    class Response:
        def raise_for_status(self):pass
    response=Response();response.text=text
    monkeypatch.setattr(context.requests,"get",lambda *a,**k:response)
    monkeypatch.setattr(context,"_cached",lambda key,loader:loader())
    r=context._series("cpi","USD")
    assert r["status"]=="OK"
    assert r["inflation_yoy_pct"]==pytest.approx(5.)
    assert len(r["history"])==2
