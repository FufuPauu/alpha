from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from finding_alphas.portfolio.markov_selection import selection_report
from finding_alphas.research.markov_selection import forecast, stress_sizing


def rising_closes():
    current = date(2024, 1, 1)
    closes = {}
    while current <= date(2026, 12, 31):
        if current.weekday() < 5:
            closes[current] = 100 * 1.003**len(closes)
        current += timedelta(days=1)
    return closes


def test_reference_stays_fixed_within_episode_and_future_closes_are_excluded():
    closes = rising_closes()
    initial = forecast(closes, through=date(2026, 12, 2))
    updated = forecast(closes, through=date(2026, 12, 5))

    assert initial["status"] == updated["status"] == "RESEARCH_ESTIMATE"
    assert initial["reference_date"] == updated["reference_date"] == "2026-12-01"
    assert initial["remaining_sessions"] == 21 and updated["remaining_sessions"] == 18
    assert initial["distance_from_reference"] == 0 < updated["distance_from_reference"]
    assert initial["probability_above_reference"] == pytest.approx(1)
    assert sum(updated["terminal_probabilities"]) == pytest.approx(1)
    assert updated["expected_net_return"] > 0
    assert updated["validation"]["blocks"] > 0
    future = {day: price for day, price in closes.items() if day < date(2026, 12, 5)}
    assert forecast(future, through=date(2026, 12, 5)) == updated


def test_estimates_need_support_from_the_current_range():
    closes = rising_closes()
    closes[date(2026, 12, 4)] *= .6
    prediction = forecast(closes, through=date(2026, 12, 5))
    assert prediction["status"] == "INSUFFICIENT_STATE_SUPPORT"
    assert "expected_net_return" not in prediction
    assert forecast(closes, through=date(2027, 1, 15))["status"] == "STALE_OR_MISSING_CLOSE"


def test_weakening_edge_reduces_the_stress_budget_and_caps_candidate_exposure():
    limits = dict(nav_cents=2_500_000, current_cents=180_000, mandate_cap_cents=250_000, available_cents=600_000)
    high = stress_sizing(dict(expected_net_return=.03, stress_loss_fraction=.20), **limits)
    low = stress_sizing(dict(expected_net_return=-.01, stress_loss_fraction=.20), **limits)
    assert high["loss_budget_cents"] == 12_500
    assert low["loss_budget_cents"] == 6_250
    assert low["reduction_to_cap_cents"] > high["reduction_to_cap_cents"]
    assert low["stress_exposure_cap_cents"] * .20 <= low["loss_budget_cents"]
    candidate = stress_sizing(dict(expected_net_return=-.01, stress_loss_fraction=.2), **(limits | {"current_cents":0}))
    assert candidate["stress_exposure_cap_cents"] == 0


def test_shortlist_keeps_all_candidates_and_exposes_a_separate_held_stress_report():
    closes = rising_closes()
    nav = dict(net_nav_cents=2_500_000, available_cents=100_000,
               positions=[dict(symbol="HELD", value_cents=200_000)])
    report = selection_report(["ABC", "MISSING"], ["HELD"], {"ABC": closes, "HELD": closes}, nav,
                              datetime(2026, 12, 5, tzinfo=timezone.utc))
    candidate, missing, held = report["rows"]
    assert report["execution_eligible"] is False
    assert candidate["symbol"] == "ABC" and candidate["sizing"]["stress_exposure_cap_cents"] <= 100_000
    assert missing["symbol"] == "MISSING" and missing["sizing"] is None
    assert held["cohort"] == "HELD" and held["sizing"]["reduction_to_cap_cents"] > 0
    assert np.isfinite(held["validation"]["brier"])
