"""Unit tests for Pydantic models."""

import pytest
from pydantic import ValidationError

from padel_booker.models import BookingPreferences, ConditionalSkipRule


VALID = {
    "start_time": "21:30",
    "duration_hours": 1.5,
    "booker_first_name": "John",
    "player_candidates": ["Ann A", "Bob B", "Cid C"],
}


@pytest.mark.unit
class TestBookingPreferences:
    """Test BookingPreferences model."""

    def test_defaults(self):
        prefs = BookingPreferences(**VALID)
        assert prefs.days_offset == 28
        assert prefs.skip_weekends is True
        assert prefs.skip_dates == []
        assert prefs.conditional_skip_rules == []
        assert prefs.schedule_enabled is False
        assert prefs.schedule_times == ["00:01"]

    def test_missing_required_fields(self):
        with pytest.raises(ValidationError) as exc_info:
            BookingPreferences()
        field_names = {e["loc"][0] for e in exc_info.value.errors()}
        assert {"start_time", "duration_hours", "booker_first_name", "player_candidates"} <= field_names

    def test_needs_three_player_candidates(self):
        with pytest.raises(ValidationError):
            BookingPreferences(**{**VALID, "player_candidates": ["Ann A", "Bob B"]})

    @pytest.mark.parametrize("value", ["24:00", "9:30", "21.30"])
    def test_rejects_bad_start_time(self, value):
        with pytest.raises(ValidationError):
            BookingPreferences(**{**VALID, "start_time": value})

    def test_schedule_times_sorted_and_deduplicated(self):
        prefs = BookingPreferences(**{**VALID, "schedule_times": ["06:00", "00:01", "06:00"]})
        assert prefs.schedule_times == ["00:01", "06:00"]

    def test_rejects_bad_schedule_time(self):
        with pytest.raises(ValidationError):
            BookingPreferences(**{**VALID, "schedule_times": ["midnight"]})

    def test_skip_dates_validated_and_sorted(self):
        prefs = BookingPreferences(**{**VALID, "skip_dates": ["2026-12-31", "2026-12-24"]})
        assert prefs.skip_dates == ["2026-12-24", "2026-12-31"]
        with pytest.raises(ValidationError):
            BookingPreferences(**{**VALID, "skip_dates": ["2026-02-30"]})


@pytest.mark.unit
class TestConditionalSkipRule:
    """Test ConditionalSkipRule model."""

    def test_weekday_only_no_date_range(self):
        """Test rule with only weekday (unconditional skip)."""
        rule = ConditionalSkipRule(weekday=3)
        assert rule.weekday == 3
        assert rule.before_date is None
        assert rule.after_date is None

    def test_before_date(self):
        """Test rule with before_date."""
        rule = ConditionalSkipRule(weekday=3, before_date="2026-01-01")
        assert rule.before_date == "2026-01-01"
        assert rule.after_date is None

    def test_after_date(self):
        """Test rule with after_date."""
        rule = ConditionalSkipRule(weekday=1, after_date="2026-06-01")
        assert rule.after_date == "2026-06-01"

    def test_both_dates(self):
        """Test rule with both before_date and after_date."""
        rule = ConditionalSkipRule(weekday=0, before_date="2025-01-01", after_date="2026-01-01")
        assert rule.before_date == "2025-01-01"
        assert rule.after_date == "2026-01-01"

    def test_weekday_must_be_0_to_6(self):
        with pytest.raises(ValidationError):
            ConditionalSkipRule(weekday=7)
