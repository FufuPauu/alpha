"""Read-only inspection of exported risk snapshots and editable formula contracts."""
from io import BytesIO
import numpy as np
from openpyxl import load_workbook
import pandas as pd
import pytest

from financial_core.matrix_analytics import evaluate_matrix
from reports.quant_workbook import build_matrix_workbook


def matrix_result(n=3, *, cap=.5, weights=None, currencies=True):
    rng = np.random.default_rng(736)
    dates = pd.bdate_range("2024-01-02", periods=310)
    histories = {f"ASSET_{i}": [dict(date=str(date.date()), close=float(close)) for date, close in
        zip(dates, 100*np.exp(np.cumsum(rng.normal(.0004, .007+i*.004, len(dates)))))] for i in range(n)}
    return evaluate_matrix(histories, weights=weights,
        currencies={name: "USD" for name in histories} if currencies else None, max_weight=cap)


def books(result):
    content = build_matrix_workbook(result)
    return (load_workbook(BytesIO(content), read_only=True, data_only=False),
            load_workbook(BytesIO(content), read_only=True, data_only=True))


@pytest.mark.parametrize("n", [2, 3, 7])
def test_export_reconciles_risk_and_concentration_to_independent_arithmetic(n):
    result = matrix_result(n)
    formulas, cached = books(result)
    try:
        ws = cached["Cartera"]
        weights = np.array([ws.cell(i+2, 2).value for i in range(n)])
        covariance = np.array([[cached["Covarianza_anual"].cell(i+2, j+2).value
                                for j in range(n)] for i in range(n)])
        vol = float(np.sqrt(weights @ covariance @ weights))
        contributions = weights * (covariance @ weights) / vol
        assert ws.cell(n+5, 2).value == pytest.approx(vol, rel=1e-13)
        assert [ws.cell(i+2, 3).value for i in range(n)] == pytest.approx(contributions, rel=1e-13)
        assert sum(ws.cell(i+2, 4).value for i in range(n)) == pytest.approx(1.)
        assert ws.cell(n+10, 2).value == pytest.approx(float(weights @ weights))
        assert ws.cell(n+12, 2).value == pytest.approx(1/float(weights @ weights))
        assert ws.cell(n+11, 2).value == pytest.approx(max(weights))
        assert ws["H2"].value == .5
        for key, row in [("historical_sharpe", n+16), ("historical_sharpe_iid", n+17)]:
            assert ws.cell(row, 2).value == result["portfolio"][key]
            formula = formulas["Cartera"].cell(row, 2).value
            assert f"$B${n+14}" in formula and "RECALCULAR EN LA APP" in formula
        for row in formulas["Cartera"].iter_rows():
            for cell in row:
                assert cell.data_type != "e"
    finally:
        formulas.close(); cached.close()


def test_export_exposes_cap_breach_and_no_cap_as_distinct_snapshot_states():
    for cap, weights, state in [(.5, [.6, .2, .2], "REVISAR"),
                                (None, [.6, .2, .2], "SIN LÍMITE")]:
        formulas, cached = books(matrix_result(cap=cap, weights=weights))
        try:
            assert cached["Cartera"]["B16"].value == state
            assert cached["Cartera"]["H2"].value == cap
            assert cached["Cartera"]["B15"].value == pytest.approx(1/.44)
            # Error cases have explicit guards; no blanket IFERROR(...,0).
            policy = formulas["Cartera"]["B16"].value
            assert "ISNUMBER($H$2)" in policy and "LÍMITE INVÁLIDO" in policy
            assert "PESOS INVÁLIDOS" in policy
            assert "IFERROR" not in policy
        finally:
            formulas.close(); cached.close()


def test_local_currency_only_export_does_not_imply_aggregate_portfolio_risk():
    result = matrix_result(currencies=False)
    assert result["portfolio"] is None
    formulas, cached = books(result)
    try:
        assert cached["Metodologia"]["B1"].value == "LOCAL_CURRENCY_ONLY"
        assert cached["Cartera"]["D7"].value is None
        assert all(cell.data_type != "f" for row in formulas["Cartera"].iter_rows() for cell in row)
    finally:
        formulas.close(); cached.close()
