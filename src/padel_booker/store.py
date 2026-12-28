"""SQLite persistence for Booking Preferences and Run history.

One file under DATA_DIR. Every call opens its own short-lived connection, so the web
handlers, the Run worker thread and the schedule thread never share one.
"""

import json
import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional

from .models import BookingPreferences, Run, RunOutcome

SCHEMA = """
CREATE TABLE IF NOT EXISTS preferences (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    schedule_since TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger TEXT NOT NULL,
    dry_run INTEGER NOT NULL,
    status TEXT NOT NULL,
    outcome TEXT,
    message TEXT,
    scheduled_for TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    preferences TEXT,
    target_date TEXT,
    booking_date TEXT,
    court TEXT,
    start_time TEXT,
    end_time TEXT,
    players TEXT,
    log TEXT
);
-- At most one Run in progress, enforced by the database rather than a flag in memory.
CREATE UNIQUE INDEX IF NOT EXISTS one_running_run ON runs(status) WHERE status = 'running';
-- A Schedule time produces at most one Run, even if two loops race for it.
CREATE UNIQUE INDEX IF NOT EXISTS one_run_per_schedule_time ON runs(scheduled_for)
    WHERE scheduled_for IS NOT NULL;
CREATE INDEX IF NOT EXISTS runs_started_at ON runs(started_at);
"""


class RunInProgress(Exception):
    """Another Run holds the single running slot."""


class AlreadyScheduled(Exception):
    """A Run already exists for this Schedule time."""


def data_dir() -> Path:
    return Path(os.getenv("DATA_DIR", "data"))


def db_path() -> Path:
    return data_dir() / "padel-booker.sqlite3"


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init() -> None:
    """Create the database and mark Runs cut off by a restart as failed."""
    data_dir().mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        _drop_screenshots(conn)
        conn.execute(
            "UPDATE runs SET status = 'finished', outcome = ?, message = ?, finished_at = ? "
            "WHERE status = 'running'",
            (
                RunOutcome.FAILED.value,
                "Interrupted: the app restarted during this Run",
                _now(),
            ),
        )


def _drop_screenshots(conn: sqlite3.Connection) -> None:
    """Runs keep no screenshots: drop the column and folder if a database still has them."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)")}
    if "screenshot" in columns:
        conn.execute("ALTER TABLE runs DROP COLUMN screenshot")
    shutil.rmtree(data_dir() / "screenshots", ignore_errors=True)


def _now() -> str:
    from .clock import now

    return now().isoformat(timespec="seconds")


# --- Booking Preferences -------------------------------------------------------------


def get_preferences() -> Optional[BookingPreferences]:
    with connect() as conn:
        row = conn.execute("SELECT data FROM preferences WHERE id = 1").fetchone()
    return BookingPreferences.model_validate_json(row["data"]) if row else None


def get_schedule_since() -> Optional[datetime]:
    """When the current Schedule took effect; Schedule times before it are never 'missed'."""
    with connect() as conn:
        row = conn.execute(
            "SELECT schedule_since FROM preferences WHERE id = 1"
        ).fetchone()
    if not row or not row["schedule_since"]:
        return None
    return datetime.fromisoformat(row["schedule_since"])


def save_preferences(prefs: BookingPreferences) -> None:
    """Save the Booking Preferences. Turning the Schedule on or changing its times restarts schedule_since."""
    old = get_preferences()
    schedule_changed = (
        old is None
        or old.schedule_enabled != prefs.schedule_enabled
        or old.schedule_times != prefs.schedule_times
    )
    now = _now()
    with connect() as conn:
        if old is None:
            conn.execute(
                "INSERT INTO preferences (id, data, updated_at, schedule_since) VALUES (1, ?, ?, ?)",
                (prefs.model_dump_json(), now, now),
            )
        elif schedule_changed:
            conn.execute(
                "UPDATE preferences SET data = ?, updated_at = ?, schedule_since = ? WHERE id = 1",
                (prefs.model_dump_json(), now, now),
            )
        else:
            conn.execute(
                "UPDATE preferences SET data = ?, updated_at = ? WHERE id = 1",
                (prefs.model_dump_json(), now),
            )


# --- Runs ----------------------------------------------------------------------------


def start_run(
    trigger: str,
    dry_run: bool,
    preferences: BookingPreferences,
    target_date: str,
    scheduled_for: Optional[str] = None,
) -> int:
    """Insert a running Run. Raises RunInProgress or AlreadyScheduled instead of starting a second one."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO runs (trigger, dry_run, status, scheduled_for, started_at, preferences, "
                "target_date, start_time) VALUES (?, ?, 'running', ?, ?, ?, ?, ?)",
                (
                    trigger,
                    int(dry_run),
                    scheduled_for,
                    _now(),
                    preferences.model_dump_json(),
                    target_date,
                    preferences.start_time,
                ),
            )
            return cur.lastrowid
    except sqlite3.IntegrityError as e:
        if "scheduled_for" in str(e):
            raise AlreadyScheduled(scheduled_for) from e
        raise RunInProgress() from e


def record_unstarted_run(
    trigger: str,
    dry_run: bool,
    outcome: RunOutcome,
    message: str,
    scheduled_for: Optional[str] = None,
) -> Optional[int]:
    """Record a Run that never started (skipped or missed). Returns None if this Schedule time already has a Run."""
    now = _now()
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO runs (trigger, dry_run, status, outcome, message, scheduled_for, started_at, "
                "finished_at) VALUES (?, ?, 'finished', ?, ?, ?, ?, ?)",
                (
                    trigger,
                    int(dry_run),
                    outcome.value,
                    message,
                    scheduled_for,
                    now,
                    now,
                ),
            )
            return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def finish_run(
    run_id: int,
    outcome: RunOutcome,
    message: str,
    *,
    booking_date: Optional[str] = None,
    court: Optional[str] = None,
    end_time: Optional[str] = None,
    players: Optional[list[str]] = None,
    log: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE runs SET status = 'finished', outcome = ?, message = ?, finished_at = ?, booking_date = ?, "
            "court = ?, end_time = ?, players = ?, log = ? WHERE id = ?",
            (
                outcome.value,
                message,
                _now(),
                booking_date,
                court,
                end_time,
                json.dumps(players) if players is not None else None,
                log,
                run_id,
            ),
        )


def _row_to_run(row: sqlite3.Row) -> Run:
    data = dict(row)
    data["dry_run"] = bool(data["dry_run"])
    data["players"] = json.loads(data["players"]) if data["players"] else None
    data["preferences"] = (
        BookingPreferences.model_validate_json(data["preferences"])
        if data["preferences"]
        else None
    )
    return Run(**data)


def get_run(run_id: int) -> Optional[Run]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row else None


def list_runs(limit: int = 50) -> list[Run]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_run(r) for r in rows]


# Everything but the log and the Preferences snapshot: what lists and charts need.
SUMMARY_COLUMNS = (
    "id, trigger, dry_run, status, outcome, message, scheduled_for, started_at, finished_at, "
    "target_date, booking_date, court, start_time, end_time, players"
)


def runs_since(day: date) -> list[Run]:
    """Runs started on or after this date, oldest first, without their log or Preferences."""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {SUMMARY_COLUMNS}, NULL AS preferences FROM runs "
            "WHERE started_at >= ? ORDER BY id",
            (day.isoformat(),),
        ).fetchall()
    return [_row_to_run(r) for r in rows]


def running_run() -> Optional[Run]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE status = 'running'").fetchone()
    return _row_to_run(row) if row else None


def has_run_for(scheduled_for: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM runs WHERE scheduled_for = ?", (scheduled_for,)
        ).fetchone()
    return row is not None


def booked_dates(on_or_after: date) -> list[str]:
    """Dates that already have a Booking made by this app (real Runs only, not Dry Runs)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT booking_date FROM runs WHERE outcome = ? AND booking_date >= ?",
            (RunOutcome.BOOKED.value, on_or_after.isoformat()),
        ).fetchall()
    return [r["booking_date"] for r in rows]


# Days of Run history kept, today included.
RETENTION_DAYS = 28


def retention_start(today: date) -> date:
    """The first day whose Runs are still kept."""
    return today - timedelta(days=RETENTION_DAYS - 1)


def prune(today: date) -> int:
    """Delete Runs from before the retention window and give the space back. Returns how many went."""
    with connect() as conn:
        deleted = conn.execute(
            "DELETE FROM runs WHERE started_at < ?",
            (retention_start(today).isoformat(),),
        ).rowcount
    if deleted:
        conn = sqlite3.connect(db_path(), timeout=10)
        try:
            conn.execute("VACUUM")
        finally:
            conn.close()
    return deleted
