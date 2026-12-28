"""Server-rendered web UI: dashboard, Run detail and the Booking Preferences form."""

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from . import schedule, stats, store
from .clock import today
from .models import BookingPreferences, ConditionalSkipRule, RunOutcome, RunTrigger
from .runner import start_run
from .utils import authenticate_user, is_booking_enabled

router = APIRouter(dependencies=[Depends(authenticate_user)], include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

WEEKDAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
OUTCOME_LABELS = {
    RunOutcome.BOOKED.value: "Booked",
    RunOutcome.DRY_RUN_OK.value: "Dry run OK",
    RunOutcome.NO_FREE_COURT.value: "No free court",
    RunOutcome.FAILED.value: "Failed",
    RunOutcome.SKIPPED.value: "Skipped",
    RunOutcome.MISSED.value: "Missed",
}
TRIGGER_LABELS = {
    RunTrigger.SCHEDULED.value: "Scheduled",
    RunTrigger.MANUAL.value: "Manual",
}
# The dashboard's outcome filter uses the charts' outcome groups.
OUTCOME_FILTERS = {key: label for key, label, _ in stats.GROUPS}
templates.env.globals.update(
    outcome_label=lambda o: OUTCOME_LABELS.get(o, o or "Running"),
    trigger_label=lambda t: TRIGGER_LABELS.get(t, t),
    weekday_name=lambda d: WEEKDAYS[date.fromisoformat(d).weekday()] if d else "",
)


# --- Skip rules as text ----------------------------------------------------------------
# One rule per line: "Thursday", "Thursday before 2026-01-01", "Thursday from 2026-03-01",
# or "Thursday from 2026-03-01 before 2026-06-01".

RULE_RE = re.compile(
    r"^(?P<day>[a-z]+)(?:\s+from\s+(?P<after>\d{4}-\d{2}-\d{2}))?(?:\s+before\s+(?P<before>\d{4}-\d{2}-\d{2}))?$",
    re.IGNORECASE,
)


def parse_skip_rules(text: str) -> list[ConditionalSkipRule]:
    rules = []
    for line in filter(None, (raw.strip() for raw in text.splitlines())):
        m = RULE_RE.match(line)
        day = m and next(
            (
                i
                for i, d in enumerate(WEEKDAYS)
                if d.lower().startswith(m["day"].lower())
            ),
            None,
        )
        if not m or day is None or len(m["day"]) < 3:
            raise ValueError(
                f"Can't read skip rule {line!r}; use e.g. 'Thursday from 2026-03-01 before 2026-06-01'"
            )
        rules.append(
            ConditionalSkipRule(
                weekday=day, after_date=m["after"], before_date=m["before"]
            )
        )
    return rules


def format_skip_rules(rules: list[ConditionalSkipRule]) -> str:
    lines = []
    for r in rules:
        line = WEEKDAYS[r.weekday]
        if r.after_date:
            line += f" from {r.after_date}"
        if r.before_date:
            line += f" before {r.before_date}"
        lines.append(line)
    return "\n".join(lines)


def _lines(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[\n,]", text) if part.strip()]


# --- Pages -------------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    error: Optional[str] = None,
    notice: Optional[str] = None,
    days: Optional[int] = None,
    outcome: Optional[str] = None,
    trigger: Optional[str] = None,
):
    # Unknown filter values fall back to "everything" rather than an error page.
    filters = {
        "days": days if days in stats.PERIODS else stats.PERIODS[-1],
        "outcome": outcome if outcome in OUTCOME_FILTERS else None,
        "trigger": trigger if trigger in TRIGGER_LABELS else None,
    }
    prefs = store.get_preferences()
    running = store.running_run()
    period_runs = store.runs_since(today() - timedelta(days=filters["days"] - 1))
    shown = stats.filter_runs(period_runs, filters["outcome"], filters["trigger"])
    by_trigger = stats.filter_runs(period_runs, trigger=filters["trigger"])
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "prefs": prefs,
            "running": running,
            "runs": shown[::-1],
            "filters": filters,
            "periods": stats.PERIODS,
            "outcome_filters": [
                (key, label, len(stats.filter_runs(by_trigger, key)))
                for key, label in OUTCOME_FILTERS.items()
            ],
            "trigger_filters": list(TRIGGER_LABELS.items()),
            "filter_url": lambda **change: _filter_url(filters, change),
            "next_run": schedule.next_run_at(prefs),
            "booking_enabled": is_booking_enabled(),
            "error": error,
            "notice": notice,
            "stats": stats.dashboard_stats(period_runs, today(), filters["days"]),
        },
    )


def _filter_url(filters: dict, change: dict) -> str:
    """The dashboard URL with some filters changed; defaults stay out of the query string."""
    merged = {**filters, **change}
    if merged["days"] == stats.PERIODS[-1]:
        merged["days"] = None
    query = urlencode({k: v for k, v in merged.items() if v is not None})
    return "/?" + query if query else "/"


@router.post("/runs")
async def run_now(request: Request):
    form = await request.form()
    dry_run = form.get("dry_run") == "true"
    prefs = store.get_preferences()
    if prefs is None:
        return RedirectResponse(
            "/?error=" + quote("Save your Booking Preferences first"), status_code=303
        )
    try:
        run_id = start_run(RunTrigger.MANUAL.value, prefs, dry_run=dry_run)
    except store.RunInProgress:
        store.record_unstarted_run(
            RunTrigger.MANUAL.value,
            dry_run,
            RunOutcome.SKIPPED,
            "Skipped: another Run was in progress",
        )
        return RedirectResponse(
            "/?error=" + quote("Another Run is in progress"), status_code=303
        )
    return RedirectResponse(f"/runs/{run_id}", status_code=303)


@router.get("/runs/{run_id}", response_class=HTMLResponse)
async def run_detail(request: Request, run_id: int):
    run = store.get_run(run_id)
    if run is None:
        return RedirectResponse(
            "/?error=" + quote(f"Run {run_id} not found"), status_code=303
        )
    return templates.TemplateResponse(request, "run.html", {"run": run})


@router.get("/preferences", response_class=HTMLResponse)
async def preferences_form(request: Request):
    prefs = store.get_preferences()
    return templates.TemplateResponse(
        request, "preferences.html", {"form": _to_form(prefs), "errors": []}
    )


@router.post("/preferences", response_class=HTMLResponse)
async def save_preferences(request: Request):
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    errors: list[str] = []
    try:
        prefs = BookingPreferences(
            start_time=form.get("start_time", ""),
            duration_hours=form.get("duration_hours") or 0,
            days_offset=form.get("days_offset") or 0,
            booker_first_name=form.get("booker_first_name", "").strip(),
            player_candidates=[
                p.strip()
                for p in form.get("player_candidates", "").splitlines()
                if p.strip()
            ],
            skip_weekends=form.get("skip_weekends") == "on",
            skip_dates=_lines(form.get("skip_dates", "")),
            conditional_skip_rules=parse_skip_rules(
                form.get("conditional_skip_rules", "")
            ),
            schedule_enabled=form.get("schedule_enabled") == "on",
            schedule_times=_lines(form.get("schedule_times", "")),
        )
    except ValidationError as e:
        errors = [
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in e.errors()
        ]
    except ValueError as e:
        errors = [str(e)]
    if errors:
        form["skip_weekends"] = form.get("skip_weekends") == "on"
        form["schedule_enabled"] = form.get("schedule_enabled") == "on"
        return templates.TemplateResponse(
            request,
            "preferences.html",
            {"form": form, "errors": errors},
            status_code=422,
        )
    store.save_preferences(prefs)
    return RedirectResponse(
        "/?notice=" + quote("Booking Preferences saved"), status_code=303
    )


def _to_form(prefs: Optional[BookingPreferences]) -> dict:
    if prefs is None:
        return {
            "start_time": "21:30",
            "duration_hours": "1.5",
            "days_offset": "28",
            "booker_first_name": "",
            "player_candidates": "",
            "skip_weekends": True,
            "skip_dates": "",
            "conditional_skip_rules": "",
            "schedule_enabled": False,
            "schedule_times": "00:01",
        }
    return {
        "start_time": prefs.start_time,
        "duration_hours": f"{prefs.duration_hours:g}",
        "days_offset": str(prefs.days_offset),
        "booker_first_name": prefs.booker_first_name,
        "player_candidates": "\n".join(prefs.player_candidates),
        "skip_weekends": prefs.skip_weekends,
        "skip_dates": "\n".join(prefs.skip_dates),
        "conditional_skip_rules": format_skip_rules(prefs.conditional_skip_rules),
        "schedule_enabled": prefs.schedule_enabled,
        "schedule_times": ", ".join(prefs.schedule_times),
    }
