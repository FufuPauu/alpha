"""Instrument identities and exports through the same shared financial core."""
from io import BytesIO
from decimal import Decimal
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import openpyxl
import pytest

from api.instrument_lab import router,OptionInput,BondInput,FundInput,evaluate_instrument
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm
from reports.instrument_workbook import build_instrument_workbook


def app():
    instance=FastAPI();instance.include_router(router)
    return instance


@pytest.mark.parametrize("kind",["call","put"])
def test_option_common_core_effective_rho_and_excel(kind):
    request=OptionInput(kind="option",currency="USD",spot=103,strike=100,time_years=.7,volatility=.28,zero_rate=.06,dividend_yield=.015,option_type=kind)
    snapshot=evaluate_instrument(request);r=snapshot["result"]
    expected=bsm(103,100,.7,.28,DiscountCurve.flat(.06),.015,kind)
    assert r["price"]==expected["price"]
    h=1e-6
    up=bsm(103,100,.7,.28,DiscountCurve.flat(.06+h),.015,kind)["price"]
    down=bsm(103,100,.7,.28,DiscountCurve.flat(.06-h),.015,kind)["price"]
    assert r["rho_per_effective_rate_point"]==pytest.approx((up-down)/(2*h)*.01,rel=1e-7)
    iv=evaluate_instrument(request.model_copy(update={"market_price":r["price"]}))["result"]["implied_volatility"]
    assert iv==pytest.approx(.28,abs=1e-10)
    assert all(c["status"]!="FAIL" for c in snapshot["checks"])
    workbook=openpyxl.load_workbook(BytesIO(build_instrument_workbook(snapshot)),data_only=True)
    assert workbook["02_Modelo"]["B7"].value==pytest.approx(r["price"])
    assert workbook["02_Modelo"]["B12"].value==pytest.approx(r["rho_per_effective_rate_point"])
    assert workbook["00_Resumen"]["B20"].value=="ORIGINAL"


@pytest.mark.parametrize("settle",[0,.125])
def test_bond_off_coupon_yield_roundtrip_and_units(settle):
    r=evaluate_instrument(BondInput(kind="bond",face=1000,coupon_rate=.045,maturity_years=5,frequency=2,settlement_fraction=settle,zero_rate=.03))
    expected_y=2*((1.03)**.5-1)
    assert r["result"]["ytm"]==pytest.approx(expected_y,abs=1e-10)
    assert r["result"]["dirty"]-r["result"]["clean"]==pytest.approx(1000*.045*settle)
    assert all(c["status"]=="PASS" for c in r["checks"])
    wb=openpyxl.load_workbook(BytesIO(build_instrument_workbook(r)),data_only=True)
    assert wb["03_Modelo"]["B11"].value==pytest.approx(expected_y,abs=1e-10)
    assert wb["03_Modelo"]["B14"].value==pytest.approx(r["result"]["dv01"])


def test_fund_decimal_exactness_and_negative_nav_review():
    snapshot=evaluate_instrument(FundInput(kind="fund",assets=["0.1","0.2"],liabilities=["0.09"],units="0.03"))
    assert Decimal(snapshot["result"]["nav"])==7
    assert Decimal(snapshot["result"]["net_assets"])==Decimal(".21")
    book=openpyxl.load_workbook(BytesIO(build_instrument_workbook(snapshot)),data_only=True)
    assert book["02_Modelo"]["B10"].value==pytest.approx(7)
    negative=evaluate_instrument(FundInput(kind="fund",assets=[10],liabilities=[20],units=1))
    assert Decimal(negative["result"]["nav"])==-10
    assert negative["status"]=="REVIEW_REQUIRED"


def test_instrument_router_persistence_and_input_guards(monkeypatch,tmp_path):
    import api.desktop
    monkeypatch.setattr(api.desktop,"CACHE",tmp_path)
    with TestClient(app()) as client:
        for body in [dict(kind="option",spot=100,strike=100,time_years=1,volatility=.2),dict(kind="bond"),dict(kind="fund",assets=[100,200],liabilities=[20],units=10)]:
            response=client.post("/desk/instruments",json=body)
            assert response.status_code==200,response.text
            result=response.json()
            assert client.get(result["downloads"]["excel"]).content.startswith(b"PK")
            downloaded=client.get(result["downloads"]["json"]).json()
            assert downloaded["result"]==result["result"]
        for body in [dict(kind="option",spot=100,strike=100,time_years=0,volatility=.2),dict(kind="bond",maturity_years=1.1,frequency=2),dict(kind="fund",assets=[10],units=0),dict(kind="fund",assets=[-1],units=1),dict(kind="option",spot=100,strike=100,time_years=1,volatility=.2,exercise_style="american")]:
            assert client.post("/desk/instruments",json=body).status_code==422


def test_market_dirty_price_drives_bond_analytics_not_model_price():
    snapshot=evaluate_instrument(BondInput(kind="bond",face=1000,coupon_rate=.04,maturity_years=8,frequency=4,settlement_fraction=.12,zero_rate=.03,market_dirty_price=950))
    assert snapshot["result"]["analytics_price"]==950
    assert snapshot["result"]["dirty"]!=950
    assert snapshot["result"]["analytics_price_basis"]=="manual market dirty price"
    assert all(c["status"]=="PASS" for c in snapshot["checks"])
