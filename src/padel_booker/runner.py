"""Starting and executing Runs.

A Run snapshots the Booking Preferences, gets its row in the store (which enforces one Run at
a time), then drives the browser in a worker thread and records its Run Outcome, log lines
and, on failure, a screenshot.
"""

import logging
import os
import threading
from datetime import timedelta
from typing import Callable, Optional

from . import clock, store
from .models import BookingPreferences, RunOutcome
from .utils import is_booking_enabled

logger = logging.getLogger("padel_booker.runner")

LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"


class _ThreadLogCapture(logging.Handler):
    """Collects every log record emitted from one thread."""

    def __init__(self, thread_id: int):
        super().__init__(level=logging.INFO)
        self.thread_id = thread_id
        self.lines: list[str] = []
        self.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self.thread_id:
            self.lines.append(self.format(record))

    def text(self) -> str:
        return "\n".join(self.lines)


def start_run(
    trigger: str,
    preferences: BookingPreferences,
    dry_run: bool = False,
    scheduled_for: Optional[str] = None,
    login_url: Optional[str] = None,
    spawn: Callable[[Callable[[], None]], None] | None = None,
) -> int:
    """Start a Run in the background and return its id.

    Raises store.RunInProgress if another Run is going, and store.AlreadyScheduled if this
    Schedule time already has a Run. ENABLE_BOOKING other than "true" forces a Dry Run.
    """
    dry_run = dry_run or not is_booking_enabled()
    target_date = (clock.today() + timedelta(days=preferences.days_offset)).isoformat()
    run_id = store.start_run(trigger, dry_run, preferences, target_date, scheduled_for)

    def work() -> None:
        execute_run(run_id, preferences, dry_run, target_date, login_url)

    (spawn or _spawn_thread)(work)
    return run_id


def _spawn_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="padel-booker-run", daemon=True).start()


def execute_run(
    run_id: int,
    preferences: BookingPreferences,
    dry_run: bool,
    target_date: str,
    login_url: Optional[str] = None,
) -> None:
    """Drive the booking site for one Run and record how it ended. Never raises."""
    capture = _ThreadLogCapture(threading.get_ident())
    root = logging.getLogger()
    root.addHandler(capture)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    try:
        _execute(run_id, preferences, dry_run, target_date, login_url, capture)
    except Exception as e:  # last resort: a Run must always end up finished
        logger.exception("Run %s crashed", run_id)
        store.finish_run(run_id, RunOutcome.FAILED, f"Error: {e}", log=capture.text())
    finally:
        root.removeHandler(capture)


def _execute(run_id, preferences, dry_run, target_date, login_url, capture) -> None:
    from .booker import PadelBooker

    username = os.getenv("BOOKER_USERNAME")
    password = os.getenv("BOOKER_PASSWORD")
    login_url = login_url or os.getenv("BOOKING_LOGIN_URL")
    if not username or not password or not login_url:
        store.finish_run(
            run_id,
            RunOutcome.FAILED,
            "BOOKER_USERNAME, BOOKER_PASSWORD and BOOKING_LOGIN_URL must be set",
        )
        return

    # Never book a date twice: dates this app already booked count as skipped.
    already_booked = store.booked_dates(clock.today())
    skip_dates = sorted(set(preferences.skip_dates) | set(already_booked))
    if already_booked:
        logger.info(
            "Skipping dates that already have a Booking: %s", ", ".join(already_booked)
        )
    logger.info(
        "Run %s: target date %s%s", run_id, target_date, " (dry run)" if dry_run else ""
    )

    with PadelBooker(confirm_booking=not dry_run) as booker:

        def fail(message: str) -> None:
            store.finish_run(
                run_id,
                RunOutcome.FAILED,
                message,
                log=capture.text(),
                screenshot=_screenshot(booker, run_id),
            )

        try:
            if not booker.login(username, password, login_url):
                fail("Login failed")
                return

            slot, end_time, found_date = booker.find_consecutive_slots_with_fallback(
                target_date,
                preferences.start_time,
                preferences.duration_hours,
                skip_weekends=preferences.skip_weekends,
                skip_dates=skip_dates,
                conditional_skip_rules=preferences.conditional_skip_rules,
            )
            if not slot:
                store.finish_run(
                    run_id,
                    RunOutcome.NO_FREE_COURT,
                    f"No free court at {preferences.start_time} on or before {target_date}",
                    log=capture.text(),
                )
                return

            players = booker.book_slot(
                slot,
                end_time,
                preferences.player_candidates,
                preferences.booker_first_name,
            )
            if not players:
                fail("Booking failed")
                return

            outcome = RunOutcome.DRY_RUN_OK if dry_run else RunOutcome.BOOKED
            verb = "Would book" if dry_run else "Booked"
            store.finish_run(
                run_id,
                outcome,
                f"{verb} {booker.found_court or 'a court'} on {found_date} "
                f"{preferences.start_time}-{end_time}",
                booking_date=found_date,
                court=booker.found_court,
                end_time=end_time,
                players=players,
                log=capture.text(),
            )
        except Exception as e:
            logger.exception("Run %s failed", run_id)
            fail(f"Error: {e}")


def _screenshot(booker, run_id: int) -> Optional[str]:
    name = f"run-{run_id}.png"
    try:
        if booker.driver.save_screenshot(str(store.screenshot_dir() / name)):
            return name
    except Exception:
        logger.warning("Could not save a screenshot for Run %s", run_id, exc_info=True)
    return None
