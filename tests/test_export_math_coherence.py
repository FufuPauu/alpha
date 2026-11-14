"""Valuation/export identities that catch plausible but inconsistent outputs."""
from dataclasses import replace
from io import BytesIO

import numpy as np
import openpyxl
import pytest

from config.valuation import ValuationConfig
from layers.layer_2_fundamental import residual_income
from reports.company_workbook import build_company_workbook
from valuation.demo import demo_context
from valuation.engine import value_model
from valuation.models import DCFAssumptions
from valuation.pipeline import analyze


def industrial_result():
    ctx = demo_context(ValuationConfig(simulations=100, exit_multiple=None))
    ctx.assumptions = replace(ctx.assumptions, non_operating_assets=75., scenario_terminal_shift=.002,
                              da_forecast=[.02,.025,.03,.035,.04],
                              capex_forecast=[.06,.055,.05,.045,.04],
                              nwc_forecast=[.05,.06,.07,.08,.09])
    return analyze(ctx)


def bank_result():
    ctx = demo_context(ValuationConfig(simulations=100, exit_multiple=None))
    ctx.data["fundamentals"].update(sector="Financial Services", book_value_per_share=12.,
                                    roe=.14, payout_ratio=.4, dividend_per_share=.65)
    return analyze(ctx)


def test_forecast_arrays_and_nonoperating_assets_reconcile_exactly():
    m = DCFAssumptions(n_years=3, da_forecast=[.01,.02,.04], capex_forecast=[.06,.03,.02],
                      nwc_forecast=[-.03,0.,.04], non_operating_assets=500.)
    r = value_model(m)
    zero = value_model(replace(m, non_operating_assets=0.))
    assert np.allclose(r.da/r.revenue, m.da_forecast)
    assert np.allclose(r.capex/r.revenue, m.capex_forecast)
    assert r.equity_value-zero.equity_value == pytest.approx(500.)
    assert r.target_price-zero.target_price == pytest.approx(500./r.diluted_shares)
    assert r.ev == zero.ev


@pytest.mark.parametrize("field,value", [("da_forecast",[-.01]),("capex_forecast",[float("nan")]),
                                          ("nwc_forecast",[float("inf")]),("non_operating_assets",-1.),
                                          ("scenario_terminal_shift",-.01)])
def test_invalid_forecast_inputs_stop_before_valuation(field,value):
    with pytest.raises(ValueError):
        value_model(replace(DCFAssumptions(), **{field:value}))


def test_workbook_exposes_same_forecasts_bridge_and_terminal_as_engine():
    result = industrial_result()
    content = build_company_workbook(result)
    cached = openpyxl.load_workbook(BytesIO(content), data_only=True)
    formulas = openpyxl.load_workbook(BytesIO(content), data_only=False)
    assert cached["01_Inputs"]["B46"].value == 75.
    assert cached["01_Inputs"]["B47"].value == .002
    assert [cached["01_Inputs"].cell(10, c).value for c in range(4,9)] == [.02,.025,.03,.035,.04]
    for name in ("03_DCF_Base","04_DCF_Bear","05_DCF_Bull"):
        assert "B46" in formulas[name]["B31"].value
    assert "B47" in formulas["04_DCF_Bear"]["B26"].value
    assert cached["06_Terminal_Puente"]["E14"].value == "NO DISPONIBLE"
    assert cached["18_Dividendos"]["B14"].value == pytest.approx(result["layers"]["2"]["metrics"]["ddm"]["target_price"])
    assert not any(c.data_type == "e" for s in cached for row in s for c in row)


def test_bank_report_values_clean_surplus_instead_of_fake_fcff():
    result = bank_result()
    metrics = result["layers"]["2"]["metrics"]
    assert "scenarios" not in metrics
    ri = metrics["residual_income"]
    assert ri["target_price"] == pytest.approx(ri["book_value_per_share"]+sum(r["pv_residual_income"] for r in ri["projection"]))
    for r in ri["projection"]:
        assert r["book_end"] == pytest.approx(r["book_start"]+r["net_income"]-r["dividends"])
    cached = openpyxl.load_workbook(BytesIO(build_company_workbook(result)),data_only=True)
    assert "03_Residual_Income" in cached.sheetnames
    assert "03_DCF_Base" not in cached.sheetnames
    assert cached["03_Residual_Income"]["B21"].value == pytest.approx(ri["target_price"])
    assert cached["00_Resumen"]["B8"].value == pytest.approx(ri["target_price"])


def test_residual_income_fades_without_terminal_excess_return():
    r = residual_income(10.,.15,.5,.08,10)
    assert r["projection"][-1]["residual_income"] == pytest.approx(0.)
    assert r["terminal_residual_income"] == 0.
    with pytest.raises(ValueError):
        residual_income(10.,.15,1.2,.08)


def test_zero_capital_does_not_erase_eva_or_manufacture_zero_roic():
    r=value_model(DCFAssumptions(invested_capital0=0.))
    assert np.isnan(r.roic[0])
    assert r.eva[0]==pytest.approx(r.nopat[0])
    from valuation.serialization import jsonable
    assert jsonable(r.roic)[0] is None
    ctx=demo_context(ValuationConfig(simulations=100))
    ctx.assumptions=replace(ctx.assumptions,invested_capital0=0.)
    result=analyze(ctx)
    cached=openpyxl.load_workbook(BytesIO(build_company_workbook(result)),data_only=True)
    assert cached["03_DCF_Base"]["D19"].value=="NO DISPONIBLE"


def test_zero_nopat_does_not_manufacture_reinvestment_rate():
    r=value_model(DCFAssumptions(ebit_margin=[0.]*10))
    assert np.isnan(r.reinvestment_rate).all()
    assert np.isnan(r.implied_g).all()
    assert np.isfinite(r.eva).all()
