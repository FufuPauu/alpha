import pytest

from finding_alphas.research.valuation import ModelInputs, operating_capital_basis, value_equity
from finding_alphas.reporting.store import Reports
from test_rebuild_models import years


def test_trade_capital_does_not_duplicate_consensus_growth(monkeypatch):
    from finding_alphas.research import valuation
    monkeypatch.setattr(valuation, "DCF_SHOCK_SD", (0,0,0,0))
    data = years()
    for row in data:
        v = row["values"]
        v.pop("current_debt_total", None)
        v.update(inventory=v["revenue"]*.1, accounts_receivable=v["revenue"]*.15,
                 accounts_payable=v["revenue"]*.05)
    current = data[0]
    revenue = current["values"]["revenue"]
    current["values"]["depreciation"] = .05*revenue
    current.update(capital_budget="OPERATING_WC_V1", consensus=[
        dict(fiscal_year=2027, revenue=dict(value=2*revenue), ebit=dict(value=.6*revenue),
             capital_expenditures=dict(value=.2*revenue))])
    v = value_equity(data,40,40,ModelInputs())
    assert v["assumptions"]["capital_budget"]["basis"] == "TRADE_PROXY"
    assert v["projections"][0]["reinvestment_ratio"] == pytest.approx(.15)
    assert v["uncertainty"]["p50"] == pytest.approx(v["price"])
    assert v["sensitivity"][4]["price"] == pytest.approx(v["price"])
    cases = v["assumptions"]["terminal_margin_cases"]
    assert cases["lower"]["price"] < v["price"] < cases["higher"]["price"]


def test_current_financial_debt_is_removed_from_operating_liabilities():
    v = dict(revenue=100, current_assets=80, cash=20, short_term_investments=10,
             current_liabilities=40, current_debt_total=5)
    rows = [{"values":v},{"values":v}]
    assert operating_capital_basis(rows)["ratio"] == pytest.approx(.15)
    assert operating_capital_basis(rows[:1])["ratio"] is None


def test_truncated_pdf_is_not_served(tmp_path):
    from uuid import uuid4
    from reportlab.pdfgen.canvas import Canvas
    reports = Reports(tmp_path)
    identifier = uuid4()
    reports.root.mkdir(parents=True)
    path = reports.path(identifier)
    path.write_bytes(b"%PDF-1.7\ntruncated")
    assert not reports.readable(identifier)
    pdf = Canvas(str(path))
    pdf.drawString(10,10,"Test")
    pdf.save()
    assert reports.readable(identifier)
