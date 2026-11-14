"""Tests for the DCF math engine and Excel export."""

from __future__ import annotations

import math

from valuation.engine import hamada_unlever, treasury_stock_diluted, value_model
from valuation.excel_export import build_dcf_workbook
from valuation.models import DCFAssumptions, DiscountConvention, ModelType, Scenario


def test_wacc_exceeds_g_and_mid_year_higher() -> None:
    result = value_model(DCFAssumptions(discount=DiscountConvention.MID_YEAR))
    assert result.wacc > result.assumptions.g_terminal  # type: ignore[union-attr]
    assert result.ev_mid_year > result.ev_year_end
    assert result.target_price > 0
    assert result.diluted_shares > 0


def test_hamada_and_tsm() -> None:
    beta_u = hamada_unlever(1.2, 0.25, 0.5)
    assert math.isclose(beta_u, 1.2 / (1 + 0.75 * 0.5), rel_tol=1e-9)
    diluted = treasury_stock_diluted(100, 10, 80, 80)
    assert math.isclose(diluted, 109.0, rel_tol=1e-9)


def test_saas_and_nol() -> None:
    model = DCFAssumptions(model_type=ModelType.SAAS, nol_balance=200.0, scenario=Scenario.BASE)
    result = value_model(model)
    assert result.mrr is not None
    assert result.nol_pv >= 0
    assert result.apv > 0


def test_excel_bytes() -> None:
    result = value_model(DCFAssumptions())
    data = build_dcf_workbook(result)
    assert data[:2] == b"PK"
    assert len(data) > 5000
