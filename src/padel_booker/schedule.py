"""The in-app Schedule: starts a Run at each Schedule time (see docs/adr/0001-in-app-schedule.md).

A background thread ticks every few seconds. Each tick looks at Schedule times from the last
24 hours that have no Run yet: within the grace window it starts one, later than that it
records the Schedule time as missed. The store's unique index on scheduled_for makes sure a
Schedule time never gets two Runs.
"""

import logging
import threading
from datetime import datetime, time, timedelta
from typing import Callable, Optional

from . import clock, runner, store
from .models import BookingPreferences, RunOutcome, RunTrigger

logger = logging.getLogger("padel_booker.schedule")

GRACE = timedelta(minutes=15)
LOOKBACK = timedelta(hours=24)
TICK_SECONDS = 20


def _instants_between(
    prefs: BookingPreferences, start: datetime, end: datetime
) -> list[datetime]:
    """Schedule times in the half-open interval (start, end], oldest first."""
    times = [time.fromisoformat(t) for t in prefs.schedule_times]
    out = []
    day = start.astimezone(clock.CLUB_TZ).date()
    while day <= end.astimezone(clock.CLUB_TZ).date():
        for t in times:
            instant = datetime.combine(day, t, tzinfo=clock.CLUB_TZ)
            if start < instant <= end:
                out.append(instant)
        day += timedelta(days=1)
    return sorted(out)


def next_run_at(
    prefs: Optional[BookingPreferences], now: Optional[datetime] = None
) -> Optional[datetime]:
    """The next Schedule time, or None when the Schedule is off."""
    if not prefs or not prefs.schedule_enabled or not prefs.schedule_times:
        return None
    now = now or clock.now()
    upcoming = _instants_between(prefs, now, now + timedelta(days=1))
    return upcoming[0] if upcoming else None


def tick(now: Optional[datetime] = None, start: Callable = runner.start_run) -> None:
    """Start or record every due Schedule time that has no Run yet."""
    prefs = store.get_preferences()
    if not prefs or not prefs.schedule_enabled:
        return
    now = now or clock.now()
    since = store.get_schedule_since() or now
    window_start = max(since, now - LOOKBACK)

    for instant in _instants_between(prefs, window_start, now):
        key = instant.isoformat()
        if store.has_run_for(key):
            continue
        if now - instant > GRACE:
            logger.warning("Missed Schedule time %s", key)
            store.record_unstarted_run(
                RunTrigger.SCHEDULED.value,
                False,
                RunOutcome.MISSED,
                f"Missed: the app was not running at {instant:%H:%M}",
                scheduled_for=key,
            )
            continue
        try:
            run_id = start(RunTrigger.SCHEDULED.value, prefs, scheduled_for=key)
            logger.info("Started scheduled Run %s for %s", run_id, key)
        except store.RunInProgress:
            store.record_unstarted_run(
                RunTrigger.SCHEDULED.value,
                False,
                RunOutcome.SKIPPED,
                "Skipped: another Run was in progress",
                scheduled_for=key,
            )
        except store.AlreadyScheduled:
            pass


def _loop(stop: threading.Event) -> None:
    last_prune = None
    while not stop.is_set():
        try:
            tick()
            today = clock.today()
            if last_prune != today:
                store.prune(today)
                last_prune = today
        except Exception:  # the Schedule must survive anything a single tick does
            logger.exception("Schedule tick failed")
        stop.wait(TICK_SECONDS)


def start_background() -> threading.Event:
    """Start the Schedule thread; set the returned event to stop it."""
    stop = threading.Event()
    threading.Thread(
        target=_loop, args=(stop,), name="padel-booker-schedule", daemon=True
    ).start()
    return stop
