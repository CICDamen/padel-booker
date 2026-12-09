"""Unit tests for the JSON API, including the legacy /api/book and /api/status endpoints."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from padel_booker import clock, store
from padel_booker.api import app
from padel_booker.models import RunOutcome

AUTH = ("admin", "secret")
MINIMAL_REQUEST = {
    "start_time": "21:30",
    "duration_hours": 1.5,
    "booker_first_name": "John",
    "player_candidates": ["John Doe"],
}


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def mock_env(monkeypatch, data_dir, no_spawn):
    monkeypatch.setenv("API_USERNAME", "admin")
    monkeypatch.setenv("API_PASSWORD", "secret")
    monkeypatch.setenv("BOOKER_USERNAME", "test_user")
    monkeypatch.setenv("BOOKER_PASSWORD", "test_pass")
    monkeypatch.setenv("BOOKING_LOGIN_URL", "https://example.com")
    monkeypatch.setenv("ENABLE_BOOKING", "true")


@pytest.mark.unit
class TestHealth:
    def test_health_needs_no_auth(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy", "service": "padel-booker"}


@pytest.mark.unit
class TestRunsApi:
    def test_requires_auth(self, client, mock_env):
        assert client.post("/api/runs").status_code == 401
        assert client.get("/api/runs").status_code == 401

    def test_refuses_without_preferences(self, client, mock_env):
        response = client.post("/api/runs", auth=AUTH)
        assert response.status_code == 400

    def test_starts_run_from_stored_preferences(
        self, client, mock_env, prefs, no_spawn
    ):
        store.save_preferences(prefs)
        response = client.post("/api/runs", json={"dry_run": True}, auth=AUTH)
        assert response.status_code == 200
        run = response.json()
        assert run["status"] == "running"
        assert run["trigger"] == "manual"
        assert run["dry_run"] is True
        assert run["target_date"] == (clock.today() + timedelta(days=28)).isoformat()
        assert len(no_spawn) == 1

    def test_body_is_optional(self, client, mock_env, prefs):
        store.save_preferences(prefs)
        response = client.post("/api/runs", auth=AUTH)
        assert response.status_code == 200
        assert response.json()["dry_run"] is False

    def test_enable_booking_off_forces_dry_run(
        self, client, mock_env, prefs, monkeypatch
    ):
        monkeypatch.setenv("ENABLE_BOOKING", "false")
        store.save_preferences(prefs)
        response = client.post("/api/runs", json={"dry_run": False}, auth=AUTH)
        assert response.json()["dry_run"] is True

    def test_second_run_is_refused_and_recorded_as_skipped(
        self, client, mock_env, prefs
    ):
        store.save_preferences(prefs)
        client.post("/api/runs", auth=AUTH)
        response = client.post("/api/runs", auth=AUTH)
        assert response.status_code == 409
        latest = client.get("/api/runs", auth=AUTH).json()[0]
        assert latest["outcome"] == RunOutcome.SKIPPED.value

    def test_get_run(self, client, mock_env, prefs):
        store.save_preferences(prefs)
        run_id = client.post("/api/runs", auth=AUTH).json()["id"]
        assert client.get(f"/api/runs/{run_id}", auth=AUTH).json()["id"] == run_id
        assert client.get("/api/runs/999", auth=AUTH).status_code == 404


@pytest.mark.unit
class TestLegacyBookEndpoint:
    def test_requires_auth(self, client, mock_env):
        assert client.post("/api/book", json=MINIMAL_REQUEST).status_code == 401
        assert (
            client.post(
                "/api/book", json=MINIMAL_REQUEST, auth=("wrong", "x")
            ).status_code
            == 401
        )

    def test_starts_a_run_and_keeps_the_old_response_shape(self, client, mock_env):
        response = client.post(
            "/api/book", json={**MINIMAL_REQUEST, "days_offset": 7}, auth=AUTH
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "started"
        assert data["booking_date"] == (clock.today() + timedelta(days=7)).isoformat()
        assert data["started_at"]
        run = store.list_runs()[0]
        assert run.trigger == "api"
        assert run.preferences.player_candidates == ["John Doe"]

    def test_login_url_in_request_overrides_env(
        self, client, mock_env, no_spawn, monkeypatch
    ):
        seen = {}
        monkeypatch.setattr(
            "padel_booker.runner.execute_run",
            lambda run_id, prefs, dry_run, target_date, login_url=None: seen.update(
                url=login_url
            ),
        )
        client.post(
            "/api/book",
            json={**MINIMAL_REQUEST, "login_url": "https://override.example.com"},
            auth=AUTH,
        )
        no_spawn[0]()
        assert seen["url"] == "https://override.example.com"

    def test_missing_login_url(self, client, mock_env, monkeypatch):
        monkeypatch.delenv("BOOKING_LOGIN_URL")
        response = client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH)
        assert response.status_code == 400
        assert "login_url" in response.json()["detail"]

    def test_missing_booker_credentials(self, client, mock_env, monkeypatch):
        monkeypatch.delenv("BOOKER_USERNAME")
        assert (
            client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH).status_code == 500
        )

    def test_while_run_in_progress(self, client, mock_env):
        client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH)
        response = client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH)
        assert response.status_code == 400
        assert "already in progress" in response.json()["detail"]


@pytest.mark.unit
class TestLegacyStatusEndpoint:
    def test_requires_auth(self, client, mock_env):
        assert client.get("/api/status").status_code == 401

    def test_initial_state(self, client, mock_env):
        assert client.get("/api/status", auth=AUTH).json() == {
            "running": False,
            "result": None,
            "started_at": None,
        }

    def test_running(self, client, mock_env):
        client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH)
        data = client.get("/api/status", auth=AUTH).json()
        assert data["running"] is True
        assert data["result"] is None

    def test_success_maps_to_old_result(self, client, mock_env):
        client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH)
        run_id = store.list_runs()[0].id
        store.finish_run(
            run_id,
            RunOutcome.BOOKED,
            "Booked",
            booking_date="2026-01-05",
            players=["A", "B", "C"],
        )
        data = client.get("/api/status", auth=AUTH).json()
        assert data["running"] is False
        assert data["result"] == {
            "status": "success",
            "message": "Booked",
            "players": ["A", "B", "C"],
            "booking_date": "2026-01-05",
        }

    def test_failure_maps_to_error(self, client, mock_env):
        client.post("/api/book", json=MINIMAL_REQUEST, auth=AUTH)
        store.finish_run(
            store.list_runs()[0].id, RunOutcome.NO_FREE_COURT, "No free court"
        )
        assert client.get("/api/status", auth=AUTH).json()["result"] == {
            "status": "error",
            "message": "No free court",
        }
