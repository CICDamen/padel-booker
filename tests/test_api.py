"""Unit tests for the JSON API."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from padel_booker import clock, store
from padel_booker.api import app
from padel_booker.models import RunOutcome

AUTH = ("admin", "secret")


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
