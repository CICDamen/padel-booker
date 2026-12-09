"""The club's clock: every date and Schedule time is Europe/Amsterdam, whatever the container's TZ says."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

CLUB_TZ = ZoneInfo("Europe/Amsterdam")


def now() -> datetime:
    """Current time, timezone-aware, in the club's timezone."""
    return datetime.now(CLUB_TZ)


def today() -> date:
    """Today's date in the club's timezone."""
    return now().date()
