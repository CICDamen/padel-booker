"""Pydantic models for the Padel Booker API."""

import re
from datetime import date
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class ConditionalSkipRule(BaseModel):
    """Rule to skip a specific weekday, optionally limited to a date range.

    - No date conditions → always skip this weekday.
      Example: {"weekday": 3}  # skip Thursday forever
    - before_date only → skip this weekday only before that date.
      Example: {"weekday": 3, "before_date": "2026-01-01"}
    - after_date only → skip this weekday on and after that date.
    - Both → skip this weekday within that window.

    weekday: 0=Monday, 1=Tuesday, 2=Wednesday, 3=Thursday, 4=Friday, 5=Saturday, 6=Sunday
    """
    weekday: int = Field(ge=0, le=6)
    before_date: Optional[str] = None
    after_date: Optional[str] = None


class BookingRequest(BaseModel):
    days_offset: int = Field(default=28, ge=0, description="Days from today to target booking date")
    login_url: Optional[str] = Field(default=None, description="Booking platform URL. Falls back to BOOKING_LOGIN_URL env var if not set.")
    start_time: str
    duration_hours: float
    booker_first_name: str
    player_candidates: List[str]
    skip_weekends: bool = True
    skip_dates: List[str] = Field(default_factory=list)
    conditional_skip_rules: List[ConditionalSkipRule] = Field(default_factory=list)


TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


class BookingPreferences(BaseModel):
    """What to book: the single, user-editable set the UI saves and every Run snapshots."""

    start_time: str = Field(pattern=TIME_PATTERN, description="Start time, HH:MM")
    duration_hours: float = Field(gt=0, le=4)
    days_offset: int = Field(default=28, ge=0, le=60, description="Target Date = today + days_offset")
    booker_first_name: str = Field(min_length=1)
    player_candidates: List[str] = Field(
        min_length=3, description="Tried in order for the three spots after the Booker"
    )
    skip_weekends: bool = Field(default=True, description="Skip Saturday and Sunday")
    skip_dates: List[str] = Field(default_factory=list)
    conditional_skip_rules: List[ConditionalSkipRule] = Field(default_factory=list)
    schedule_enabled: bool = False
    schedule_times: List[str] = Field(default_factory=lambda: ["00:01"])

    @field_validator("skip_dates")
    @classmethod
    def _valid_dates(cls, values: List[str]) -> List[str]:
        for v in values:
            date.fromisoformat(v)
        return sorted(set(values))

    @field_validator("schedule_times")
    @classmethod
    def _valid_times(cls, values: List[str]) -> List[str]:
        for v in values:
            if not re.match(TIME_PATTERN, v):
                raise ValueError(f"Schedule time must be HH:MM, got {v!r}")
        return sorted(set(values))

    @field_validator("player_candidates")
    @classmethod
    def _strip_players(cls, values: List[str]) -> List[str]:
        return [v.strip() for v in values if v.strip()]


class RunOutcome(str, Enum):
    BOOKED = "booked"
    DRY_RUN_OK = "dry_run_ok"
    NO_FREE_COURT = "no_free_court"
    FAILED = "failed"
    SKIPPED = "skipped"
    MISSED = "missed"


class RunTrigger(str, Enum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    # The pre-UI POST /api/book endpoint, kept until the homelab CronJob is retired.
    LEGACY_API = "api"


class Run(BaseModel):
    """One attempt to make a Booking, as stored in the Run history."""

    id: int
    trigger: str
    dry_run: bool
    status: str
    outcome: Optional[str] = None
    message: Optional[str] = None
    scheduled_for: Optional[str] = None
    started_at: str
    finished_at: Optional[str] = None
    preferences: Optional[BookingPreferences] = None
    target_date: Optional[str] = None
    booking_date: Optional[str] = None
    court: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    players: Optional[List[str]] = None
    log: Optional[str] = None
    screenshot: Optional[str] = None
