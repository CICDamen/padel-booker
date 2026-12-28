"""Unit tests for the Run history statistics behind the dashboard charts."""

from datetime import date

import pytest

from padel_booker import stats
from padel_booker.models import Run

TODAY = date(2026, 12, 10)


def run(id, outcome, started="2026-12-10T00:01:00", dry_run=False, trigger="scheduled"):
    return Run(
        id=id,
        trigger=trigger,
        dry_run=dry_run,
        status="finished" if outcome else "running",
        outcome=outcome,
        started_at=started,
        finished_at=started if outcome else None,
    )


@pytest.mark.unit
class TestStats:
    def test_summary_counts_only_real_attempts(self):
        runs = [
            run(1, "booked"),
            run(2, "no_free_court"),
            run(3, "dry_run_ok", dry_run=True),
            run(4, "skipped"),
            run(5, None),
        ]
        s = stats.summary(runs)
        assert (s.booked, s.attempts, s.success_rate, s.runs) == (1, 2, 50, 4)

    def test_outcome_mix_groups_skipped_and_missed(self):
        mix = stats.outcome_mix([run(1, "skipped"), run(2, "missed"), run(3, "booked")])
        assert [(s.key, s.count) for s in mix] == [("booked", 1), ("skipped", 2)]

    def test_daily_chart_has_a_column_per_day_and_stacks_outcomes(self):
        runs = [
            run(1, "booked"),
            run(2, "failed"),
            run(3, "booked", started="2026-12-01T00:01:00"),
            run(4, "booked", started="2026-10-01T00:01:00"),  # outside the window
        ]
        chart = stats.daily_chart(runs, TODAY, 28)
        assert len(chart.columns) == 28
        last = chart.columns[-1]
        assert [b.cls for b in last.bars] == ["booked", "failed"]
        assert last.title == "Thu 10 Dec: Booked 1, Failed 1"
        assert [label for _, label in chart.y_ticks] == ["0", "1", "2"]

    def test_week_chart_labels_every_day(self):
        chart = stats.daily_chart([], TODAY, 7)
        assert len(chart.columns) == len(chart.x_ticks) == 7

    def test_filter_runs_by_outcome_group_and_trigger(self):
        runs = [
            run(1, "booked"),
            run(2, "missed", trigger="manual"),
            run(3, "skipped"),
            run(4, None),
        ]
        ids = lambda rs: [r.id for r in rs]  # noqa: E731
        assert ids(stats.filter_runs(runs)) == [1, 2, 3, 4]
        assert ids(stats.filter_runs(runs, "skipped")) == [2, 3]
        assert ids(stats.filter_runs(runs, "skipped", "scheduled")) == [3]
        assert ids(stats.filter_runs(runs, trigger="manual")) == [2]
