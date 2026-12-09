"""Unit tests for the in-app Schedule."""

from datetime import datetime

import pytest

from padel_booker import schedule, store
from padel_booker.clock import CLUB_TZ
from padel_booker.models import RunOutcome


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=CLUB_TZ)


@pytest.fixture
def saved(data_dir, prefs, monkeypatch):
    """Preferences saved with the Schedule taking effect on 2026-01-01 12:00."""
    with monkeypatch.context() as m:
        m.setattr(store, "_now", lambda: "2026-01-01T12:00:00+01:00")
        store.save_preferences(prefs)
    return prefs


class Recorder:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, trigger, prefs, scheduled_for=None, **kw):
        if self.error:
            raise self.error
        self.calls.append(scheduled_for)
        return store.start_run(trigger, False, prefs, "2026-02-01", scheduled_for)


@pytest.mark.unit
class TestTick:
    def test_starts_run_at_schedule_time(self, saved):
        start = Recorder()
        schedule.tick(now=at("2026-01-02T00:01:20"), start=start)
        assert start.calls == ["2026-01-02T00:01:00+01:00"]

    def test_never_starts_the_same_time_twice(self, saved):
        start = Recorder()
        schedule.tick(now=at("2026-01-02T00:01:20"), start=start)
        store.finish_run(store.list_runs()[0].id, RunOutcome.BOOKED, "ok")
        schedule.tick(now=at("2026-01-02T00:02:00"), start=start)
        assert len(start.calls) == 1

    def test_starts_late_within_grace(self, saved):
        start = Recorder()
        schedule.tick(now=at("2026-01-02T00:15:00"), start=start)
        assert len(start.calls) == 1

    def test_records_missed_after_grace(self, saved):
        start = Recorder()
        schedule.tick(now=at("2026-01-02T00:30:00"), start=start)
        assert start.calls == []
        run = store.list_runs()[0]
        assert run.outcome == RunOutcome.MISSED.value
        assert run.scheduled_for == "2026-01-02T00:01:00+01:00"

    def test_times_before_schedule_took_effect_are_not_missed(self, saved):
        schedule.tick(now=at("2026-01-01T13:00:00"), start=Recorder())
        assert store.list_runs() == []

    def test_skipped_when_another_run_is_going(self, saved):
        schedule.tick(
            now=at("2026-01-02T00:01:10"), start=Recorder(error=store.RunInProgress())
        )
        run = store.list_runs()[0]
        assert run.outcome == RunOutcome.SKIPPED.value

    def test_nothing_when_schedule_off(self, saved):
        store.save_preferences(saved.model_copy(update={"schedule_enabled": False}))
        start = Recorder()
        schedule.tick(now=at("2026-01-02T00:01:10"), start=start)
        assert start.calls == []

    def test_nothing_without_preferences(self, data_dir):
        start = Recorder()
        schedule.tick(now=at("2026-01-02T00:01:10"), start=start)
        assert start.calls == []


@pytest.mark.unit
class TestNextRunAt:
    def test_next_time_today_or_tomorrow(self, prefs):
        prefs = prefs.model_copy(update={"schedule_times": ["00:01", "18:00"]})
        assert schedule.next_run_at(prefs, at("2026-01-02T12:00:00")) == at(
            "2026-01-02T18:00:00"
        )
        assert schedule.next_run_at(prefs, at("2026-01-02T19:00:00")) == at(
            "2026-01-03T00:01:00"
        )

    def test_none_when_off(self, prefs):
        assert (
            schedule.next_run_at(prefs.model_copy(update={"schedule_enabled": False}))
            is None
        )
        assert schedule.next_run_at(None) is None

    def test_across_dst_change(self, prefs):
        # Clocks go back on 2026-10-25; 00:01 that day is still +02:00
        assert (
            schedule.next_run_at(prefs, at("2026-10-24T23:00:00"))
            .utcoffset()
            .total_seconds()
            == 7200
        )
