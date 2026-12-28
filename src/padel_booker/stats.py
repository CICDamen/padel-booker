"""Run history statistics, dashboard filters and the geometry of the dashboard charts.

The charts are inline SVG rendered by the template; everything that needs arithmetic
(scales, bar positions, ticks) is computed here so the template only draws.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from .models import Run, RunOutcome
from .store import RETENTION_DAYS

# Outcome groups in stacking order (bottom to top) and legend order.
# Skipped and Missed share a group: both mean "no attempt was made".
GROUPS = [
    ("booked", "Booked", {RunOutcome.BOOKED.value}),
    ("dry_run_ok", "Dry run OK", {RunOutcome.DRY_RUN_OK.value}),
    ("no_free_court", "No free court", {RunOutcome.NO_FREE_COURT.value}),
    (
        "skipped",
        "Skipped / missed",
        {RunOutcome.SKIPPED.value, RunOutcome.MISSED.value},
    ),
    ("failed", "Failed", {RunOutcome.FAILED.value}),
]
GROUP_OF = {o: key for key, _, outcomes in GROUPS for o in outcomes}

PERIODS = (7, 14, RETENTION_DAYS)  # dashboard periods in days, today included

# Plot geometry (SVG user units; the SVG scales to its container width).
WIDTH, HEIGHT = 640, 150
LEFT, RIGHT, TOP, BOTTOM = 30, 4, 10, 22
GAP = 2  # surface gap between stacked segments and between columns


@dataclass
class Bar:
    x: float
    y: float
    w: float
    h: float
    cls: str = ""

    def __post_init__(self):
        self.x, self.y, self.w, self.h = (
            round(v, 1) for v in (self.x, self.y, self.w, self.h)
        )


@dataclass
class Column:
    """One x-slot: its segments, a full-height hit target and a tooltip."""

    hit: Bar
    title: str
    bars: list[Bar] = field(default_factory=list)


@dataclass
class Chart:
    columns: list[Column]
    y_ticks: list[tuple[float, str]]  # (y, label)
    x_ticks: list[tuple[float, str]]  # (x, label)
    width: int = WIDTH
    height: int = HEIGHT
    left: int = LEFT
    right_edge: int = WIDTH - RIGHT
    baseline: int = HEIGHT - BOTTOM


@dataclass
class Segment:
    key: str
    label: str
    count: int
    share: float  # 0..100


def _nice_max(value: float) -> float:
    """Smallest 1/2/5 x 10^n at or above value."""
    if value <= 0:
        return 1
    step = 1
    while True:
        for m in (1, 2, 5):
            if m * step >= value:
                return m * step
        step *= 10


def _y_scale(top_value: float):
    plot_h = HEIGHT - TOP - BOTTOM
    return lambda v: plot_h * v / top_value


def _slots(n: int) -> tuple[float, float]:
    slot = (WIDTH - LEFT - RIGHT) / n
    return slot, slot - GAP


def daily_chart(runs: list[Run], today: date, days: int) -> Chart:
    """Stacked columns: finished Runs per day by outcome group, over the last `days` days."""
    first = today - timedelta(days=days - 1)
    counts: dict[date, dict[str, int]] = {
        first + timedelta(days=i): {k: 0 for k, _, _ in GROUPS} for i in range(days)
    }
    for run in runs:
        day = date.fromisoformat(run.started_at[:10])
        group = GROUP_OF.get(run.outcome or "")
        if group and day in counts:
            counts[day][group] += 1

    top = _nice_max(max((sum(c.values()) for c in counts.values()), default=0))
    scale = _y_scale(top)
    slot, bar_w = _slots(days)
    baseline = HEIGHT - BOTTOM
    columns, x_ticks = [], []
    for i, (day, by_group) in enumerate(counts.items()):
        x = LEFT + i * slot + GAP / 2
        parts = [f"{label} {by_group[k]}" for k, label, _ in GROUPS if by_group[k]]
        title = f"{day.strftime('%a %d %b')}: " + (
            ", ".join(parts) if parts else "no Runs"
        )
        col = Column(hit=Bar(x - GAP / 2, TOP, slot, baseline - TOP), title=title)
        y = baseline
        for k, _, _ in GROUPS:
            if not by_group[k]:
                continue
            h = scale(by_group[k])
            # Leave a surface gap above every segment but the bottom one.
            gap = GAP if y < baseline else 0
            col.bars.append(Bar(x, y - h, bar_w, max(h - gap, 1), cls=k))
            y -= h
        columns.append(col)
        if (days - 1 - i) % (7 if days > 7 else 1) == 0:
            x_ticks.append((round(x + bar_w / 2, 1), day.strftime("%d %b").lstrip("0")))
    return Chart(columns, _y_ticks(top, scale, lambda v: str(int(v))), x_ticks)


def _y_ticks(
    top: float, scale, fmt, clean=lambda v: v == int(v)
) -> list[tuple[float, str]]:
    """Ticks at 0, the top and, when it is a clean value, halfway."""
    baseline = HEIGHT - BOTTOM
    values = [0, top / 2, top] if clean(top / 2) else [0, top]
    return [(round(baseline - scale(v), 1), fmt(v)) for v in values]


def outcome_mix(runs: list[Run]) -> list[Segment]:
    counts = {k: 0 for k, _, _ in GROUPS}
    for run in runs:
        if group := GROUP_OF.get(run.outcome or ""):
            counts[group] += 1
    total = sum(counts.values())
    return [
        Segment(k, label, counts[k], 100 * counts[k] / total)
        for k, label, _ in GROUPS
        if total and counts[k]
    ]


@dataclass
class Summary:
    booked: int
    attempts: int  # real Runs that tried to book: booked, no free court or failed
    success_rate: Optional[int]  # percent
    runs: int


def summary(runs: list[Run]) -> Summary:
    real = [r for r in runs if not r.dry_run]
    booked = sum(r.outcome == RunOutcome.BOOKED.value for r in real)
    attempts = sum(
        r.outcome
        in (
            RunOutcome.BOOKED.value,
            RunOutcome.NO_FREE_COURT.value,
            RunOutcome.FAILED.value,
        )
        for r in real
    )
    return Summary(
        booked=booked,
        attempts=attempts,
        success_rate=round(100 * booked / attempts) if attempts else None,
        runs=sum(r.status == "finished" for r in runs),
    )


def filter_runs(
    runs: list[Run], outcome: Optional[str] = None, trigger: Optional[str] = None
) -> list[Run]:
    """Runs in an outcome group and with a trigger; None matches any."""
    return [
        r
        for r in runs
        if (outcome is None or GROUP_OF.get(r.outcome or "") == outcome)
        and (trigger is None or r.trigger == trigger)
    ]


def dashboard_stats(runs: list[Run], today: date, days: int) -> dict:
    """Everything the dashboard's tiles and charts need, from the Runs of the last `days` days."""
    return {
        "summary": summary(runs),
        "mix": outcome_mix(runs),
        "daily": daily_chart(runs, today, days),
        "groups": [(k, label) for k, label, _ in GROUPS],
    }
