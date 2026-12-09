"""Unit tests for executing a Run against a mocked PadelBooker."""

from unittest.mock import MagicMock, patch

import pytest

from padel_booker import runner, store
from padel_booker.models import RunOutcome


@pytest.fixture
def env(monkeypatch, data_dir):
    monkeypatch.setenv("BOOKER_USERNAME", "u")
    monkeypatch.setenv("BOOKER_PASSWORD", "p")
    monkeypatch.setenv("BOOKING_LOGIN_URL", "https://example.com")


@pytest.fixture
def booker():
    instance = MagicMock()
    instance.login.return_value = True
    instance.find_consecutive_slots_with_fallback.return_value = (
        "slot",
        "23:00",
        "2026-02-02",
    )
    instance.book_slot.return_value = ["Ann A", "Bob B", "Cid C"]
    instance.found_court = "Padel indoor 2"
    instance.driver.save_screenshot.return_value = True
    with patch("padel_booker.booker.PadelBooker") as cls:
        cls.return_value.__enter__.return_value = instance
        instance.cls = cls
        yield instance


def run(prefs, dry_run=False):
    run_id = store.start_run("manual", dry_run, prefs, "2026-02-02")
    runner.execute_run(run_id, prefs, dry_run, "2026-02-02")
    return store.get_run(run_id)


@pytest.mark.unit
class TestExecuteRun:
    def test_booked(self, env, prefs, booker):
        result = run(prefs)
        assert result.outcome == RunOutcome.BOOKED.value
        assert result.booking_date == "2026-02-02"
        assert result.court == "Padel indoor 2"
        assert result.end_time == "23:00"
        assert result.players == ["Ann A", "Bob B", "Cid C"]
        booker.cls.assert_called_once_with(confirm_booking=True)

    def test_dry_run_never_confirms(self, env, prefs, booker):
        result = run(prefs, dry_run=True)
        assert result.outcome == RunOutcome.DRY_RUN_OK.value
        assert result.message.startswith("Would book")
        booker.cls.assert_called_once_with(confirm_booking=False)

    def test_no_free_court(self, env, prefs, booker):
        booker.find_consecutive_slots_with_fallback.return_value = (None, None, None)
        result = run(prefs)
        assert result.outcome == RunOutcome.NO_FREE_COURT.value
        assert result.screenshot is None

    def test_login_failure_takes_screenshot(self, env, prefs, booker):
        booker.login.return_value = False
        result = run(prefs)
        assert result.outcome == RunOutcome.FAILED.value
        assert result.message == "Login failed"
        assert result.screenshot == f"run-{result.id}.png"

    def test_exception_is_recorded_as_failed(self, env, prefs, booker):
        booker.book_slot.side_effect = RuntimeError("boom")
        result = run(prefs)
        assert result.outcome == RunOutcome.FAILED.value
        assert "boom" in result.message

    def test_driver_setup_failure_is_recorded(self, env, prefs, booker):
        booker.cls.side_effect = RuntimeError(
            "CHROMEDRIVER_PATH environment variable is not set"
        )
        result = run(prefs)
        assert result.status == "finished"
        assert result.outcome == RunOutcome.FAILED.value

    def test_missing_credentials(self, env, prefs, booker, monkeypatch):
        monkeypatch.delenv("BOOKER_PASSWORD")
        result = run(prefs)
        assert result.outcome == RunOutcome.FAILED.value
        booker.cls.assert_not_called()

    def test_dates_already_booked_are_skipped(self, env, prefs, booker, monkeypatch):
        monkeypatch.setattr(store, "booked_dates", lambda today: ["2026-02-02"])
        run(prefs.model_copy(update={"skip_dates": ["2026-03-01"]}))
        kwargs = booker.find_consecutive_slots_with_fallback.call_args.kwargs
        assert kwargs["skip_dates"] == ["2026-02-02", "2026-03-01"]

    def test_log_lines_are_captured(self, env, prefs, booker):
        result = run(prefs)
        assert "target date 2026-02-02" in result.log


@pytest.mark.unit
def test_start_run_spawns_and_records(data_dir, prefs, no_spawn, monkeypatch):
    monkeypatch.setenv("ENABLE_BOOKING", "true")
    run_id = runner.start_run("manual", prefs)
    assert store.get_run(run_id).status == "running"
    assert len(no_spawn) == 1
    with pytest.raises(store.RunInProgress):
        runner.start_run("manual", prefs)
