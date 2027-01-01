"""Directional forecasts and stress sizing from completed EUR equity closes."""

from datetime import timedelta
from functools import lru_cache
from math import floor, isfinite

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .risk import empirical_tail


VERSION = "equity-markov-1"
EPISODE_SESSIONS = 21
DISTANCE_BANDS = (.01, .03, .08)
NEUTRAL = len(DISTANCE_BANDS) + 1
STATE_COUNT = 2 * NEUTRAL + 1
MIN_TRAIN_CLOSES = 126
MIN_STATE_TRANSITIONS = 15
ROUND_TRIP_COST = .004
MIN_STRESS_DROP = .10
MAX_NAV_LOSS_BUDGET = .005


def _states(distance):
    magnitude = 1 + np.searchsorted(DISTANCE_BANDS, np.abs(distance), side="right")
    return NEUTRAL + np.sign(distance).astype(int) * magnitude


def _fit(prices):
    windows = sliding_window_view(prices, EPISODE_SESSIONS + 1)
    offsets = windows / windows[:, :1] - 1
    states = _states(offsets)
    transitions = STATE_COUNT * states[:, :-1] + states[:, 1:]
    counts = np.bincount(transitions.ravel(), minlength=STATE_COUNT**2).reshape(STATE_COUNT, STATE_COUNT)
    support = counts.sum(axis=1)
    matrix = np.divide(counts, support[:, None], out=np.eye(STATE_COUNT), where=support[:, None] > 0)
    terminal = offsets[:, -1]
    samples = tuple(terminal[states[:, -1] == i] for i in range(STATE_COUNT))
    # A range encountered within an episode can have no observed terminal.
    # Keep it observable from its actual members and disclose that probability.
    representatives = tuple(sample if sample.size else offsets[states == i] for i, sample in enumerate(samples))
    return matrix, support, representatives, np.array([sample.size == 0 for sample in samples]), windows


def _forecast(prices, elapsed, model):
    matrix, support, samples, unobserved_terminal, windows = model
    current = prices[-1] / prices[-1 - elapsed] - 1
    state = int(_states(current))
    if support[state] < MIN_STATE_TRANSITIONS:
        return None
    remaining = EPISODE_SESSIONS - elapsed
    terminal_probability = np.linalg.matrix_power(matrix, remaining)[state]
    returns = [(1 + sample) / (1 + current) - 1 - ROUND_TRIP_COST for sample in samples]
    expected = [float(sample.mean()) if sample.size else 0. for sample in returns]
    profitable = [float((sample > 0).mean()) if sample.size else 0. for sample in returns]
    baseline = windows[:, -1] / windows[:, elapsed] - 1 - ROUND_TRIP_COST
    return dict(
        state=state-NEUTRAL,
        state_transitions=int(support[state]),
        terminal_probabilities=terminal_probability.tolist(),
        proxy_terminal_probability=float(terminal_probability @ unobserved_terminal),
        probability_above_reference=float(terminal_probability[NEUTRAL + 1:].sum()),
        probability_below_reference=float(terminal_probability[:NEUTRAL].sum()),
        probability_net_gain=float(terminal_probability @ profitable),
        baseline_net_gain=float((baseline > 0).mean()),
        expected_net_return=float(terminal_probability @ expected),
    )


@lru_cache(maxsize=256)
def _estimate(series, elapsed):
    prices = np.asarray(series, dtype=float)
    remaining = EPISODE_SESSIONS - elapsed
    errors, baseline_errors = [], []
    first = max(MIN_TRAIN_CLOSES - 1, int(len(prices) * .6))
    for end in range(first, len(prices) - remaining, remaining + 1)[-32:]:
        prefix = prices[:end + 1]
        prediction = _forecast(prefix, elapsed, _fit(prefix))
        if prediction is None:
            continue
        outcome = prices[end + remaining] / prices[end] - 1 > ROUND_TRIP_COST
        errors.append((prediction["probability_net_gain"] - outcome)**2)
        baseline_errors.append((prediction["baseline_net_gain"] - outcome)**2)
    brier = float(np.mean(errors)) if errors else None
    baseline = float(np.mean(baseline_errors)) if errors else None
    validation = dict(blocks=len(errors), brier=brier, baseline_brier=baseline,
                      status="INSUFFICIENT_BLOCKS" if len(errors) < 12 else
                      "LOWER_BRIER" if brier < baseline else "BASELINE_MATCHES_OR_WINS")
    prediction = _forecast(prices, elapsed, _fit(prices))
    if prediction is None:
        return dict(status="INSUFFICIENT_STATE_SUPPORT", validation=validation)
    losses = 1 - prices[remaining:] / prices[:-remaining]
    _, es = empirical_tail(losses, .95)
    return dict(status="RESEARCH_ESTIMATE",validation=validation,
                stress_loss_fraction=min(1., max(MIN_STRESS_DROP, es) + ROUND_TRIP_COST),
                **prediction)


def forecast(closes, *, through):
    """Anchor a forecast episode on the first observed close of the month."""
    days = sorted(day for day,price in closes.items() if day < through and isfinite(price) and price > 0)[-512:]
    if not days or through - days[-1] > timedelta(days=7):
        return dict(status="STALE_OR_MISSING_CLOSE")
    # A long interruption would turn one apparent transition into several sessions.
    breaks = [i for i in range(1,len(days)) if days[i]-days[i-1]>timedelta(days=7)]
    days = days[breaks[-1]:] if breaks else days
    if len(days) < MIN_TRAIN_CLOSES:
        return dict(status="INSUFFICIENT_CLOSES", observations=len(days), through=days[-1].isoformat())
    first_month_close = next(i for i,day in enumerate(days) if (day.year,day.month) == (days[-1].year,days[-1].month))
    elapsed = (len(days) - 1 - first_month_close) % EPISODE_SESSIONS
    anchor = days[-1 - elapsed]
    values = tuple(float(closes[day]) for day in days)
    return _estimate(values,elapsed) | dict(observations=len(days), through=days[-1].isoformat(),
        reference_date=anchor.isoformat(), reference_index_eur=float(closes[anchor]),
        distance_from_reference=values[-1]/float(closes[anchor])-1,
        remaining_sessions=EPISODE_SESSIONS-elapsed)


def stress_sizing(prediction, *, nav_cents, current_cents, mandate_cap_cents, available_cents):
    """Cap a long position under the stated stress, with a tighter loss budget as edge falls."""
    edge = prediction["expected_net_return"]
    stress = prediction["stress_loss_fraction"]
    scale = .5 + .5 * min(1.,max(0.,edge / .03))
    budget = floor(nav_cents * MAX_NAV_LOSS_BUDGET * scale)
    exposure_cap = min(mandate_cap_cents, floor(budget / stress))
    if current_cents == 0:
        exposure_cap = min(exposure_cap, available_cents) if edge > 0 else 0
    return dict(loss_budget_cents=budget, stress_exposure_cap_cents=exposure_cap,
                modeled_loss_cents=round(current_cents*stress),
                reduction_to_cap_cents=max(0,current_cents-exposure_cap))
