"""Pytest configuration and fixtures for padel-booker tests."""

import os
import pytest
from datetime import datetime, timedelta


@pytest.fixture
def booker_credentials():
    """Fixture providing booker credentials from environment."""
    username = os.getenv("BOOKER_USERNAME")
    password = os.getenv("BOOKER_PASSWORD")

    if not username or not password:
        pytest.skip("BOOKER_USERNAME and BOOKER_PASSWORD environment variables must be set")

    return {
        "username": username,
        "password": password,
        "login_url": "https://houten.baanreserveren.nl/"
    }


@pytest.fixture
def tomorrow_date():
    """Fixture providing tomorrow's date in YYYY-MM-DD format."""
    return (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")


@pytest.fixture
def chromedriver_path():
    """Fixture providing chromedriver path."""
    path = os.getenv("CHROMEDRIVER_PATH")
    if not path:
        pytest.skip("CHROMEDRIVER_PATH environment variable must be set")
    return path


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """A fresh, initialised SQLite store under a temporary DATA_DIR."""
    from padel_booker import store

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    store.init()
    return tmp_path


@pytest.fixture
def prefs():
    """Valid Booking Preferences."""
    from padel_booker.models import BookingPreferences

    return BookingPreferences(
        start_time="21:30",
        duration_hours=1.5,
        days_offset=28,
        booker_first_name="John",
        player_candidates=["Ann A", "Bob B", "Cid C", "Dee D"],
        schedule_enabled=True,
        schedule_times=["00:01"],
    )


@pytest.fixture
def no_spawn(monkeypatch):
    """Start Runs without launching the browser thread; returns the captured work callables."""
    from padel_booker import runner

    spawned = []
    monkeypatch.setattr(runner, "_spawn_thread", spawned.append)
    return spawned
