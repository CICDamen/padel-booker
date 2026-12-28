"""Unit tests for the SQLite store."""

from datetime import date

import pytest

from padel_booker import store
from padel_booker.models import RunOutcome


@pytest.mark.unit
class TestPreferences:
    def test_empty_store_has_no_preferences(self, data_dir):
        assert store.get_preferences() is None
        assert store.get_schedule_since() is None

    def test_round_trip(self, data_dir, prefs):
        store.save_preferences(prefs)
        assert store.get_preferences() == prefs

    def test_schedule_since_moves_only_when_schedule_changes(
        self, data_dir, prefs, monkeypatch
    ):
        stamps = iter(
            [
                "2026-01-01T10:00:00+01:00",
                "2026-01-02T10:00:00+01:00",
                "2026-01-03T10:00:00+01:00",
            ]
        )
        monkeypatch.setattr(store, "_now", lambda: next(stamps))
        store.save_preferences(prefs)
        store.save_preferences(prefs.model_copy(update={"start_time": "20:00"}))
        assert store.get_schedule_since().isoformat() == "2026-01-01T10:00:00+01:00"
        store.save_preferences(prefs.model_copy(update={"schedule_times": ["00:05"]}))
        assert store.get_schedule_since().isoformat() == "2026-01-03T10:00:00+01:00"


@pytest.mark.unit
class TestRuns:
    def test_only_one_running_run(self, data_dir, prefs):
        store.start_run("manual", False, prefs, "2026-01-05")
        with pytest.raises(store.RunInProgress):
            store.start_run("manual", False, prefs, "2026-01-05")

    def test_finished_run_frees_the_slot(self, data_dir, prefs):
        run_id = store.start_run("manual", False, prefs, "2026-01-05")
        store.finish_run(run_id, RunOutcome.FAILED, "x")
        store.start_run("manual", False, prefs, "2026-01-05")

    def test_one_run_per_schedule_time(self, data_dir, prefs):
        key = "2026-01-05T00:01:00+01:00"
        run_id = store.start_run(
            "scheduled", False, prefs, "2026-02-02", scheduled_for=key
        )
        store.finish_run(run_id, RunOutcome.BOOKED, "ok")
        with pytest.raises(store.AlreadyScheduled):
            store.start_run("scheduled", False, prefs, "2026-02-02", scheduled_for=key)
        assert (
            store.record_unstarted_run("scheduled", False, RunOutcome.MISSED, "x", key)
            is None
        )
        assert store.has_run_for(key)

    def test_init_marks_interrupted_runs_failed(self, data_dir, prefs):
        run_id = store.start_run("manual", False, prefs, "2026-01-05")
        store.init()
        run = store.get_run(run_id)
        assert run.status == "finished"
        assert run.outcome == RunOutcome.FAILED.value
        assert "restarted" in run.message

    def test_finish_run_stores_details(self, data_dir, prefs):
        run_id = store.start_run("manual", False, prefs, "2026-01-05")
        store.finish_run(
            run_id,
            RunOutcome.BOOKED,
            "ok",
            booking_date="2026-01-05",
            court="Padel 2",
            end_time="23:00",
            players=["A", "B", "C"],
            log="line",
        )
        run = store.get_run(run_id)
        assert (run.court, run.end_time, run.players, run.log) == (
            "Padel 2",
            "23:00",
            ["A", "B", "C"],
            "line",
        )
        assert run.preferences == prefs
        assert run.start_time == "21:30"

    def test_booked_dates_ignores_dry_runs_and_past(self, data_dir, prefs):
        for outcome, booked in [
            (RunOutcome.BOOKED, "2026-01-05"),
            (RunOutcome.DRY_RUN_OK, "2026-01-06"),
            (RunOutcome.BOOKED, "2025-12-01"),
        ]:
            run_id = store.start_run("manual", False, prefs, booked)
            store.finish_run(run_id, outcome, "", booking_date=booked)
        assert store.booked_dates(date(2026, 1, 1)) == ["2026-01-05"]

    def test_prune_keeps_the_last_28_days(self, data_dir, prefs, monkeypatch):
        def run_at(stamp):
            monkeypatch.setattr(store, "_now", lambda: stamp)
            run_id = store.start_run("manual", False, prefs, "2026-01-05")
            store.finish_run(run_id, RunOutcome.FAILED, "x", log="line\n" * 1000)
            return run_id

        old = run_at("2025-12-13T23:59:00+01:00")
        first_kept = run_at("2025-12-14T00:01:00+01:00")
        fresh = run_at("2026-01-10T00:01:00+01:00")

        assert store.prune(date(2026, 1, 10)) == 1
        assert store.get_run(old) is None
        assert store.get_run(first_kept) is not None
        assert store.get_run(fresh) is not None
        assert store.prune(date(2026, 1, 10)) == 0

    def test_runs_since_leaves_out_log_and_preferences(self, data_dir, prefs):
        run_id = store.start_run("manual", False, prefs, "2026-01-05")
        store.finish_run(run_id, RunOutcome.BOOKED, "ok", log="details")
        [run] = store.runs_since(date(2000, 1, 1))
        assert (run.id, run.outcome, run.log, run.preferences) == (
            run_id,
            "booked",
            None,
            None,
        )

    def test_init_drops_screenshots(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        with store.connect() as conn:
            conn.executescript(store.SCHEMA)
            conn.execute("ALTER TABLE runs ADD COLUMN screenshot TEXT")
        shots = store.data_dir() / "screenshots"
        shots.mkdir()
        (shots / "run-1.png").write_bytes(b"png")

        store.init()

        with store.connect() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)")}
        assert "screenshot" not in columns
        assert not shots.exists()
