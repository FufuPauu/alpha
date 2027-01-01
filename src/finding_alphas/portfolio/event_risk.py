"""Decision-time earnings guard shared with transaction settlement and replay."""
from datetime import date, datetime, timedelta, timezone

from finding_alphas.market_data.models import number


def earnings_from_profile(profile, observed):
    start = number(profile.get("earningsTimestampStart"))
    end = number(profile.get("earningsTimestampEnd"))
    confirmed = number(profile.get("earningsTimestamp"))
    earliest, latest = (start, end) if start and end else (confirmed, confirmed)
    if earliest and latest and earliest <= latest and 0 <= earliest <= 4102444800 and latest <= 4102444800:
        return dict(start=datetime.fromtimestamp(earliest, timezone.utc).date().isoformat(),
                    end=datetime.fromtimestamp(latest, timezone.utc).date().isoformat(),
                    observed_at=observed.isoformat(), source="YAHOO_PROFILE", estimated=earliest != latest)
    return None


def earnings_block(snapshot, clock, *, days=3):
    event = snapshot.get("earnings_event")
    if not event or not event.get("source"):
        return False
    observed = datetime.fromisoformat(event["observed_at"])
    if not timedelta(0) <= clock-observed <= timedelta(days=14):
        return False
    first, last = date.fromisoformat(event["start"]), date.fromisoformat(event["end"])
    return clock.date() <= last and first <= clock.date()+timedelta(days=days)
