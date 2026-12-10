"""Unit tests for the Run history statistics behind the dashboard charts."""

from datetime import date

import pytest

from padel_booker import stats
from padel_booker.models import Run

TODAY = date(2026, 12, 10)


def run(id, outcome, started="2026-12-10T00:01:00", secs=60, dry_run=False):
    finished = None
    if outcome:
        m, s = divmod(1 * 60 + secs, 60)
        finished = f"{started[:14]}{m:02d}:{s:02d}"
    return Run(
        id=id,
        trigger="scheduled",
        dry_run=dry_run,
        status="finished" if outcome else "running",
        outcome=outcome,
        started_at=started,
        finished_at=finished,
    )


@pytest.mark.unit
class TestStats:
    def test_summary_counts_only_real_attempts(self):
        runs = [
            run(1, "booked"),
            run(2, "no_free_court"),
            run(3, "dry_run_ok", dry_run=True),
            run(4, "skipped", secs=0),
            run(5, None),
        ]
        s = stats.summary(runs)
        assert (s.booked, s.attempts, s.success_rate, s.runs) == (1, 2, 50, 4)

    def test_skipped_and_running_runs_have_no_duration(self):
        assert stats.duration_seconds(run(1, "skipped")) is None
        assert stats.duration_seconds(run(2, None)) is None
        assert stats.duration_seconds(run(3, "failed", secs=90)) == 90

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
        chart = stats.daily_chart(runs, TODAY)
        assert len(chart.columns) == stats.DAYS
        last = chart.columns[-1]
        assert [b.cls for b in last.bars] == ["booked", "failed"]
        assert last.title == "Thu 10 Dec: Booked 1, Failed 1"
        assert [label for _, label in chart.y_ticks] == ["0", "1", "2"]

    def test_duration_chart_links_bars_to_runs(self):
        chart = stats.duration_chart([run(7, "booked", secs=50), run(8, "skipped")])
        assert len(chart.columns) == 1
        assert chart.columns[0].hit.href == "/runs/7"
        assert [label for _, label in chart.y_ticks] == ["0s", "30s", "1m"]

    def test_duration_chart_without_timed_runs(self):
        assert stats.duration_chart([run(1, "missed")]) is None
