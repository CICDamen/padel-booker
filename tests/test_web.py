"""Unit tests for the web UI."""

import pytest
from fastapi.testclient import TestClient

from padel_booker import store
from padel_booker.api import app
from padel_booker.models import ConditionalSkipRule, RunOutcome
from padel_booker.web import format_skip_rules, parse_skip_rules

AUTH = ("admin", "secret")

VALID_FORM = {
    "start_time": "21:30",
    "duration_hours": "1.5",
    "days_offset": "28",
    "booker_first_name": "John",
    "player_candidates": "Ann A\nBob B\nCid C\n",
    "skip_weekends": "on",
    "skip_dates": "2026-12-24\n2026-12-31",
    "conditional_skip_rules": "Friday\nThursday from 2026-03-01 before 2026-06-01",
    "schedule_enabled": "on",
    "schedule_times": "00:01, 06:00",
}


@pytest.fixture
def client(monkeypatch, data_dir, no_spawn):
    monkeypatch.setenv("API_USERNAME", "admin")
    monkeypatch.setenv("API_PASSWORD", "secret")
    monkeypatch.setenv("ENABLE_BOOKING", "true")
    return TestClient(app, follow_redirects=False)


@pytest.mark.unit
class TestPages:
    def test_pages_require_auth(self, client):
        for path in ["/", "/preferences", "/runs/1"]:
            assert client.get(path).status_code == 401

    def test_dashboard_without_preferences(self, client):
        response = client.get("/", auth=AUTH)
        assert response.status_code == 200
        assert "No Booking Preferences yet" in response.text

    def test_dashboard_warns_when_booking_disabled(self, client, monkeypatch):
        monkeypatch.setenv("ENABLE_BOOKING", "false")
        assert "every Run is a Dry Run" in client.get("/", auth=AUTH).text

    def test_save_preferences(self, client):
        response = client.post("/preferences", data=VALID_FORM, auth=AUTH)
        assert response.status_code == 303
        prefs = store.get_preferences()
        assert prefs.player_candidates == ["Ann A", "Bob B", "Cid C"]
        assert prefs.schedule_times == ["00:01", "06:00"]
        assert prefs.skip_dates == ["2026-12-24", "2026-12-31"]
        assert prefs.conditional_skip_rules[1] == ConditionalSkipRule(
            weekday=3, after_date="2026-03-01", before_date="2026-06-01"
        )
        assert "Next scheduled Run" in client.get("/", auth=AUTH).text

    def test_unchecked_boxes_mean_off(self, client):
        form = {
            k: v
            for k, v in VALID_FORM.items()
            if k not in ("skip_weekends", "schedule_enabled")
        }
        client.post("/preferences", data=form, auth=AUTH)
        prefs = store.get_preferences()
        assert prefs.skip_weekends is False
        assert prefs.schedule_enabled is False

    def test_invalid_preferences_are_not_saved(self, client):
        response = client.post(
            "/preferences",
            data={**VALID_FORM, "player_candidates": "Ann A", "start_time": "25:00"},
            auth=AUTH,
        )
        assert response.status_code == 422
        assert "Not saved" in response.text
        assert store.get_preferences() is None

    def test_preferences_form_round_trips(self, client):
        client.post("/preferences", data=VALID_FORM, auth=AUTH)
        text = client.get("/preferences", auth=AUTH).text
        assert "Thursday from 2026-03-01 before 2026-06-01" in text
        assert "00:01, 06:00" in text

    def test_run_now_requires_preferences(self, client):
        response = client.post("/runs", data={"dry_run": "true"}, auth=AUTH)
        assert response.status_code == 303
        assert "error=" in response.headers["location"]

    def test_run_now_and_detail(self, client):
        client.post("/preferences", data=VALID_FORM, auth=AUTH)
        response = client.post("/runs", data={"dry_run": "true"}, auth=AUTH)
        assert response.status_code == 303
        location = response.headers["location"]
        page = client.get(location, auth=AUTH)
        assert page.status_code == 200
        assert "Dry run (no confirmation)" in page.text
        assert 'http-equiv="refresh"' in page.text

    def test_second_run_now_is_refused(self, client):
        client.post("/preferences", data=VALID_FORM, auth=AUTH)
        client.post("/runs", data={"dry_run": "true"}, auth=AUTH)
        response = client.post("/runs", data={"dry_run": "true"}, auth=AUTH)
        assert "Another%20Run%20is%20in%20progress" in response.headers["location"]


@pytest.mark.unit
class TestSkipRuleText:
    def test_round_trip(self):
        text = "Friday\nThursday before 2026-01-01\nTuesday from 2026-03-01\nMonday from 2026-03-01 before 2026-06-01"
        assert format_skip_rules(parse_skip_rules(text)) == text

    def test_abbreviations(self):
        assert parse_skip_rules("thu")[0].weekday == 3

    @pytest.mark.parametrize(
        "line",
        ["Funday", "Th", "Thursday after 2026-01-01", "Thursday before tomorrow"],
    )
    def test_rejects_unreadable_lines(self, line):
        with pytest.raises(ValueError):
            parse_skip_rules(line)


@pytest.mark.unit
class TestDashboardCharts:
    def test_charts_and_clickable_rows(self, client, prefs):
        run_id = store.start_run("manual", False, prefs, "2027-01-07")
        store.finish_run(run_id, RunOutcome.BOOKED, "ok", booking_date="2027-01-07")
        text = client.get("/", auth=AUTH).text
        assert "Runs per day" in text
        assert "Booking success" in text
        assert 'class="clickable"' in text
        assert f'href="/runs/{run_id}"' in text

    def test_no_charts_without_runs(self, client):
        assert "Runs per day" not in client.get("/", auth=AUTH).text


@pytest.mark.unit
class TestDashboardFilters:
    @pytest.fixture
    def runs(self, prefs):
        booked = store.start_run("scheduled", False, prefs, "2027-01-07")
        store.finish_run(booked, RunOutcome.BOOKED, "booked it")
        missed = store.record_unstarted_run(
            "manual", False, RunOutcome.MISSED, "missed it"
        )
        return booked, missed

    def rows(self, text):
        return [line for line in text.splitlines() if 'class="row-link"' in line]

    def test_unfiltered_shows_every_run(self, client, runs):
        assert len(self.rows(client.get("/", auth=AUTH).text)) == 2

    def test_outcome_filter(self, client, runs):
        booked, _ = runs
        text = client.get("/?outcome=booked", auth=AUTH).text
        assert [f'href="/runs/{booked}"' in r for r in self.rows(text)] == [True]
        assert "clear filters" in text

    def test_trigger_filter(self, client, runs):
        _, missed = runs
        text = client.get("/?trigger=manual", auth=AUTH).text
        assert [f'href="/runs/{missed}"' in r for r in self.rows(text)] == [True]

    def test_unknown_filter_values_show_everything(self, client, runs):
        response = client.get("/?days=99&outcome=nope&trigger=x", auth=AUTH)
        assert response.status_code == 200
        assert len(self.rows(response.text)) == 2
        assert "clear filters" not in response.text

    def test_filter_links_keep_the_other_filters(self, client, runs):
        text = client.get("/?trigger=manual", auth=AUTH).text
        assert 'href="/?days=7&amp;trigger=manual"' in text
        assert 'href="/?outcome=failed&amp;trigger=manual"' in text
