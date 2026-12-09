"""Unit tests for the nightly scheduler."""

import json
from datetime import datetime, time as dtime, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from padel_booker import scheduler
from padel_booker.scheduler import next_run, parse_schedule_time, run_once, trigger_booking

AMS = ZoneInfo("Europe/Amsterdam")
AT = dtime(0, 1)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(scheduler.time, "sleep", lambda s: None)


@pytest.mark.unit
class TestNextRun:
    def test_later_today(self):
        now = datetime(2026, 12, 9, 0, 0, 30, tzinfo=AMS)
        assert next_run(now, AT, AMS) == datetime(2026, 12, 9, 0, 1, tzinfo=AMS)

    def test_rolls_to_tomorrow_after_run_time(self):
        now = datetime(2026, 12, 9, 0, 1, 0, 500000, tzinfo=AMS)
        assert next_run(now, AT, AMS) == datetime(2026, 12, 10, 0, 1, tzinfo=AMS)

    def test_exactly_at_run_time_goes_to_tomorrow(self):
        now = datetime(2026, 12, 9, 0, 1, tzinfo=AMS)
        assert next_run(now, AT, AMS) == datetime(2026, 12, 10, 0, 1, tzinfo=AMS)

    def test_utc_input_uses_local_date(self):
        # 23:30 UTC on Dec 8 is 00:30 on Dec 9 in Amsterdam (winter, UTC+1)
        now = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc)
        assert next_run(now, AT, AMS) == datetime(2026, 12, 10, 0, 1, tzinfo=AMS)

    def test_summer_time_offset(self):
        now = datetime(2026, 7, 1, 12, 0, tzinfo=AMS)
        result = next_run(now, AT, AMS)
        assert result.utcoffset().total_seconds() == 2 * 3600
        assert result.astimezone(timezone.utc) == datetime(2026, 7, 1, 22, 1, tzinfo=timezone.utc)

    def test_across_dst_change(self):
        # Clocks go forward on 2026-03-29; run stays at 00:01 local
        now = datetime(2026, 3, 28, 12, 0, tzinfo=AMS)
        assert next_run(now, AT, AMS) == datetime(2026, 3, 29, 0, 1, tzinfo=AMS)


@pytest.mark.unit
class TestParseScheduleTime:
    def test_valid(self):
        assert parse_schedule_time("00:01") == dtime(0, 1)

    @pytest.mark.parametrize("value", ["0001", "25:00", "aa:bb", ""])
    def test_invalid(self, value):
        with pytest.raises(ValueError):
            parse_schedule_time(value)


@pytest.mark.unit
class TestTriggerBooking:
    def test_success(self):
        client = MagicMock()
        client.book.return_value = (200, {"booking_date": "2027-01-06"})
        assert trigger_booking(client, {}) is True
        assert client.book.call_count == 1

    def test_client_error_not_retried(self):
        client = MagicMock()
        client.book.return_value = (400, {"detail": "Booking already in progress"})
        assert trigger_booking(client, {}) is False
        assert client.book.call_count == 1

    def test_connection_error_retried_then_succeeds(self):
        client = MagicMock()
        client.book.side_effect = [OSError("refused"), (200, {})]
        assert trigger_booking(client, {}) is True
        assert client.book.call_count == 2

    def test_gives_up_on_persistent_server_error(self):
        client = MagicMock()
        client.book.return_value = (500, {})
        assert trigger_booking(client, {}) is False
        assert client.book.call_count == scheduler.TRIGGER_ATTEMPTS


@pytest.mark.unit
class TestRunOnce:
    def test_success_flow(self, tmp_path):
        request_file = tmp_path / "request.json"
        request_file.write_text(json.dumps({"start_time": "21:30"}))
        client = MagicMock()
        client.book.return_value = (200, {"booking_date": "2027-01-06"})
        client.status.side_effect = [
            (200, {"running": True, "result": None}),
            (200, {"running": False, "result": {"status": "success"}}),
        ]
        assert run_once(client, request_file, status_timeout=60) is True
        client.book.assert_called_once_with({"start_time": "21:30"})

    def test_booking_error_result(self, tmp_path):
        request_file = tmp_path / "request.json"
        request_file.write_text("{}")
        client = MagicMock()
        client.book.return_value = (200, {})
        client.status.return_value = (200, {"running": False, "result": {"status": "error"}})
        assert run_once(client, request_file, status_timeout=60) is False

    def test_missing_request_file(self, tmp_path):
        client = MagicMock()
        assert run_once(client, tmp_path / "nope.json", status_timeout=60) is False
        client.book.assert_not_called()
