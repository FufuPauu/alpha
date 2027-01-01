"""Shared research and settlement liquidity limits, including minimum tickets."""
from datetime import datetime, timezone
from math import fsum

from finding_alphas.market_data.models import number
from .accounting import TRADE_CASH_SQL


MIN_DAILY_TURNOVER_EUR = 500_000
MAX_ORDER_VOLUME_FRACTION = .01


def daily_liquidity(closes, volumes, *, eur_per_price_unit):
    """Estimate traded EUR using each of the last 20 completed daily closes."""
    volumes = [number(value) for value in volumes[-20:]]
    closes = [number(value) for value in closes[-20:]]
    rate = number(eur_per_price_unit)
    if len(volumes)!=20 or any(value is None or value<0 for value in volumes):
        return None,None
    average_volume = fsum(volumes)/20
    if len(closes)!=20 or any(value is None or value<=0 for value in closes) or rate is None or rate<=0:
        return average_volume,None
    return average_volume,number(fsum(close*volume for close,volume in zip(closes,volumes))/20*rate)


def purchase_capacity_cents(snapshot, *, user_order=False):
    volume = number((snapshot.get("metrics") or {}).get("daily_turnover_eur"))
    if volume is None or volume <= 0 or (not user_order and volume < MIN_DAILY_TURNOVER_EUR):
        return 0
    return int(volume * (MAX_ORDER_VOLUME_FRACTION * 100))


def purchase_liquidity_reason(snapshot, notional_cents):
    capacity = purchase_capacity_cents(snapshot)
    if not capacity:
        return "PURCHASE_LIQUIDITY_UNVERIFIED"
    if notional_cents > capacity:
        return "ORDER_VOLUME_PARTICIPATION_LIMIT"
    return None


def remaining_purchase_capacity(conn, snapshot, clock, *, user_order=False):
    # A conservative UTC-day budget, shared by all writers under the account lock.
    start = datetime.combine(clock.astimezone(timezone.utc).date(), datetime.min.time(), timezone.utc)
    spent = conn.execute(f"""SELECT coalesce(sum({TRADE_CASH_SQL}),0) AS spent FROM paper_event
                            WHERE symbol=%s AND kind='BUY' AND at BETWEEN %s AND %s""",
                         (snapshot["symbol"], start, clock)).fetchone()["spent"]
    return max(0, purchase_capacity_cents(snapshot,user_order=user_order)-int(spent))
