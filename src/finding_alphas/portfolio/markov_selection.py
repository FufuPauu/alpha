"""Publish Markov evidence alongside the manager's fundamental shortlist."""

from collections import defaultdict

from finding_alphas.research.markov_selection import (EPISODE_SESSIONS, MAX_NAV_LOSS_BUDGET, MIN_STRESS_DROP,
                                                      ROUND_TRIP_COST, VERSION, forecast, stress_sizing)
from .allocation import ENTRY_LIMIT, INDIVIDUAL_LIMIT


def selection_report(choices, held, histories, nav, clock):
    capital = nav["net_nav_cents"]
    values = defaultdict(list)
    for lot in nav["positions"]:
        values[lot["symbol"]].append(lot["value_cents"])
    rows = []
    for symbol in dict.fromkeys([*choices, *held]):
        prediction = forecast(histories.get(symbol, {}), through=clock.date())
        position_values = values.get(symbol, [])
        current = None if any(value is None for value in position_values) else sum(position_values)
        sizing = None
        if prediction["status"] == "RESEARCH_ESTIMATE" and capital and capital > 0 and current is not None:
            sizing = stress_sizing(prediction, nav_cents=capital, current_cents=current,
                                   mandate_cap_cents=int(capital*(INDIVIDUAL_LIMIT if symbol in held else ENTRY_LIMIT)),
                                   available_cents=nav["available_cents"])
        rows.append(dict(symbol=symbol, cohort="HELD" if symbol in held else "CANDIDATE",
                         exposure_cents=current, sizing=sizing, **prediction))
    rows.sort(key=lambda row: (row["cohort"] != "CANDIDATE", row["status"] != "RESEARCH_ESTIMATE",
                               -row.get("expected_net_return", 0.)/row.get("remaining_sessions",1),row["symbol"]))
    return dict(version=VERSION, as_of=clock.isoformat(), execution_eligible=False, rows=rows,
                episode_sessions=EPISODE_SESSIONS, round_trip_cost=ROUND_TRIP_COST,
                min_stress_drop=MIN_STRESS_DROP, max_nav_loss_budget=MAX_NAV_LOSS_BUDGET)
