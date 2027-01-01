from datetime import date
from unittest.mock import Mock

import pytest

from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
from finding_alphas.portfolio.hub_adaptive import signal, valid_inputs
from finding_alphas.research.financial_hub_pipeline import (
    capture_daily_history, capture_tool_call, persist_capture, verify_capture,
)
from finding_alphas.research.hub_inputs import primary_listing
from finding_alphas.research.math_approval import review_snapshot
from test_financial_hub_screener_and_math import approved_snapshot
from test_hub_adaptive import asset


@pytest.mark.parametrize("ev", [0, -100])
def test_nonpositive_ev_has_no_terminal_fraction(tmp_path, ev):
    client = Mock()
    client.call_tool.return_value = {"value": 10}
    snap = approved_snapshot(persist_capture(tmp_path, capture_tool_call(client, "get_financials", {})))
    val = snap["valuation"]
    price = (ev-5)/10
    val.update(price=price, upside=price/10-1)
    base = val["scenarios"]["BASE"]
    base.update(ev=ev, equity=ev-5, price=price, terminal_pv=ev-100, terminal_share=None)
    assert review_snapshot(snap)["delivery_allowed"]
    base["terminal_share"] = 0
    assert not review_snapshot(snap)["delivery_allowed"]
    del base["terminal_share"]
    assert not review_snapshot(snap)["delivery_allowed"]
    base.update(terminal_share=None, terminal_pv=None)
    assert not review_snapshot(snap)["delivery_allowed"]


def test_history_retries_only_size_errors_and_archives_actual_window(tmp_path):
    client = Mock()
    size = FinancialHubMCPError("Financial Hub: RESPUESTA_DEMASIADO_GRANDE")
    client.call_tool.side_effect = [size, size, {"structuredContent": {"data": {}}}]
    packet = capture_daily_history(client, 123)
    assert verify_capture(persist_capture(tmp_path, packet))
    assert packet["arguments"] == client.call_tool.call_args.args[1]
    requests = [call.args[1]["params"] for call in client.call_tool.call_args_list]
    assert requests[0]["range"] == "5y"
    assert [(date.fromisoformat(r["to"])-date.fromisoformat(r["from"])).days
            for r in requests[1:]] == [1461, 1278]
    client.reset_mock()
    client.call_tool.side_effect = FinancialHubMCPError("expired")
    with pytest.raises(FinancialHubMCPError, match="expired"):
        capture_daily_history(client, 123)
    assert client.call_tool.call_count == 1


def test_milan_segment_requires_same_listing_and_currency():
    resolved = dict(mic="XMIL", currency="EUR", listingId=248600, isPrimary=True)
    segment = resolved | dict(mic="MTAA")
    assert primary_listing(dict(primaryListing=segment), resolved) == segment
    for changed in (dict(mic="XNAS"), dict(listingId=2), dict(currency="USD")):
        with pytest.raises(ValueError):
            primary_listing(dict(primaryListing=segment | changed), resolved)


def test_near_miss_is_explained_without_rounding_the_decision():
    s = asset()
    s["thesis"].update(combined=100*1.101**3/.9975**2, rate=.1012, stress_price=110)
    result = signal(s, dict(weight=0, estimate=0))
    assert result["model_net"] == pytest.approx(.101)
    assert "2,00 pb" in result["entry_blocker"]
    s["valuation"]["price"] = -1
    assert "residual" in valid_inputs(s)
