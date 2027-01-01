"""Separate dated valuation references from executable live quotes."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def bounded_held_reference(mark,clock):
    """Freshly corroborated last trade in the current session, for risk only."""
    quote = mark.get("quote") or {}
    if (mark.get("status") not in {"OBSERVED","STALE"} or quote.get("session_open") is not True
            or quote.get("trade_matches_daily_bar") is not True):
        return False
    try:
        observed = datetime.fromisoformat(quote["observed_at"])
        retrieved = datetime.fromisoformat(quote["retrieved_at"])
        start = datetime.fromisoformat(quote["session_start"])
        end = datetime.fromisoformat(quote["session_end"])
        fx_date = datetime.fromisoformat(mark["fx"]["date"]).date()
        return (start <= observed <= retrieved <= clock+timedelta(seconds=90) and start <= clock < end
                and timedelta(minutes=26) < clock-observed <= timedelta(minutes=90)
                and timedelta(seconds=-90) <= clock-retrieved <= timedelta(minutes=3)
                and 0 <= (clock.date()-fx_date).days <= 5)
    except (KeyError,TypeError,ValueError):
        return False


def planning_quote_reason(mark,clock):
    quote = mark.get("quote") or {}
    try:
        stamp = datetime.fromisoformat(quote["observed_at"])
        age = (clock-stamp).total_seconds()
        start = datetime.fromisoformat(quote["session_start"]) if quote.get("session_start") else None
        end = datetime.fromisoformat(quote["session_end"]) if quote.get("session_end") else None
    except (KeyError,ValueError,TypeError):
        return "QUOTE_UNDATED"
    if age < -90:
        return "QUOTE_EXPIRED"
    if quote.get("session_open") is True or (start and end and start<=clock<end):
        return None if age<=26*60 and (not start or start<=stamp) and (not end or clock<end) else "QUOTE_EXPIRED"
    if age<=28*3600:
        return None
    # Holiday and weekend NAV can use the latest close corroborated by the daily chart.
    try:
        retrieved = datetime.fromisoformat(quote["retrieved_at"])
        tz = ZoneInfo(quote.get("exchange_timezone") or "UTC")
        local_now,local_stamp = clock.astimezone(tz),stamp.astimezone(tz)
        recent_fetch = -90<=(clock-retrieved).total_seconds()<=10*60
        weekend = local_now.weekday()>=5 and local_stamp.weekday()==4
        before_open = start is not None and clock<start and start.astimezone(tz).date()==local_now.date()
        days = (local_now.date()-local_stamp.date()).days
        if recent_fetch and 0<=days<=4:
            if (quote.get("session_open") is False and start and clock<start<=clock+timedelta(days=4)
                    and quote.get("last_regular_close_date")==local_stamp.date().isoformat()):
                return None
            if (weekend or before_open) and local_stamp.weekday()==4:
                return None
    except (KeyError,ValueError,TypeError,ZoneInfoNotFoundError):
        pass
    return "QUOTE_EXPIRED"
