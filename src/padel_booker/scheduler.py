"""Deprecated: external nightly trigger for the old homelab CronJob.

The app now runs its own Schedule (padel_booker.schedule). This module and the legacy
/api/book and /api/status endpoints stay only until the CronJob in homelab-k3s is retired;
delete them together afterwards.

Runs as a long-lived process (e.g. a sidecar container). Every day at
SCHEDULE_TIME in SCHEDULE_TZ it POSTs the booking request from REQUEST_FILE
to the API, then polls /api/status until the booking finishes and logs the
outcome.

Usage:
    python -m padel_booker.scheduler          # run forever, fire daily
    python -m padel_booker.scheduler --once   # trigger one booking now and exit

Environment variables:
    BOOKER_API_URL   Base URL of the API (default http://localhost:8080)
    API_USERNAME     Basic auth username for the API
    API_PASSWORD     Basic auth password for the API
    REQUEST_FILE     JSON booking request body (default data/request.json)
    SCHEDULE_TIME    Daily trigger time HH:MM (default 00:01)
    SCHEDULE_TZ      IANA timezone for SCHEDULE_TIME (default Europe/Amsterdam)
    STATUS_TIMEOUT   Max seconds to wait for a booking to finish (default 900)
"""

import argparse
import base64
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger("padel_booker.scheduler")

TRIGGER_ATTEMPTS = 5
TRIGGER_RETRY_DELAY = 10
STATUS_POLL_INTERVAL = 15
MAX_SLEEP_CHUNK = 60


def parse_schedule_time(value: str) -> dtime:
    """Parse an HH:MM string into a time object."""
    try:
        hours, minutes = value.split(":")
        return dtime(int(hours), int(minutes))
    except ValueError as e:
        raise ValueError(f"SCHEDULE_TIME must be HH:MM, got {value!r}") from e


def next_run(now: datetime, at: dtime, tz: ZoneInfo) -> datetime:
    """Return the next datetime strictly after `now` at wall-clock time `at` in `tz`."""
    local_now = now.astimezone(tz)
    candidate = datetime.combine(local_now.date(), at, tzinfo=tz)
    if candidate <= local_now:
        candidate = datetime.combine(local_now.date() + timedelta(days=1), at, tzinfo=tz)
    return candidate


def sleep_until(target: datetime) -> None:
    """Sleep until `target`, in short chunks so clock changes/suspends don't cause drift."""
    while True:
        remaining = (target - datetime.now(target.tzinfo)).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, MAX_SLEEP_CHUNK))


class ApiClient:
    """Minimal stdlib HTTP client for the Padel Booker API."""

    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        self.auth_header = f"Basic {token}"

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method)
        req.add_header("Authorization", self.auth_header)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read() or b"{}")
            except json.JSONDecodeError:
                payload = {}
            return e.code, payload

    def book(self, body: dict) -> tuple[int, dict]:
        return self._request("POST", "/api/book", body)

    def status(self) -> tuple[int, dict]:
        return self._request("GET", "/api/status")


def trigger_booking(client: ApiClient, body: dict) -> bool:
    """POST the booking request, retrying on connection errors and 5xx. Returns True if started."""
    for attempt in range(1, TRIGGER_ATTEMPTS + 1):
        try:
            code, payload = client.book(body)
        except (urllib.error.URLError, OSError) as e:
            logger.warning("Attempt %d/%d: API unreachable: %s", attempt, TRIGGER_ATTEMPTS, e)
        else:
            if code == 200:
                logger.info("Booking started for %s", payload.get("booking_date"))
                return True
            if code < 500:
                # 4xx (bad auth, bad request, already running) won't fix itself by retrying
                logger.error("Booking rejected (HTTP %d): %s", code, payload)
                return False
            logger.warning("Attempt %d/%d: HTTP %d: %s", attempt, TRIGGER_ATTEMPTS, code, payload)
        if attempt < TRIGGER_ATTEMPTS:
            time.sleep(TRIGGER_RETRY_DELAY)
    logger.error("Giving up after %d attempts", TRIGGER_ATTEMPTS)
    return False


def wait_for_result(client: ApiClient, timeout: float) -> dict | None:
    """Poll /api/status until the booking finishes. Returns the result dict, or None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(STATUS_POLL_INTERVAL)
        try:
            code, payload = client.status()
        except (urllib.error.URLError, OSError) as e:
            logger.warning("Status check failed: %s", e)
            continue
        if code == 200 and not payload.get("running"):
            return payload.get("result")
    return None


def run_once(client: ApiClient, request_file: Path, status_timeout: float) -> bool:
    """Trigger one booking and log its outcome. Returns True on a successful booking."""
    # Re-read every run so edits to the request file apply without a restart
    try:
        body = json.loads(request_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.error("Cannot read booking request from %s: %s", request_file, e)
        return False

    if not trigger_booking(client, body):
        return False

    result = wait_for_result(client, status_timeout)
    if result is None:
        logger.error("Booking did not finish within %ss", status_timeout)
        return False
    if result.get("status") == "success":
        logger.info("Booking succeeded: %s", result)
        return True
    logger.error("Booking failed: %s", result)
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="Trigger one booking now and exit")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

    username = os.getenv("API_USERNAME")
    password = os.getenv("API_PASSWORD")
    if not username or not password:
        logger.error("API_USERNAME and API_PASSWORD must be set")
        return 2

    client = ApiClient(os.getenv("BOOKER_API_URL", "http://localhost:8080"), username, password)
    request_file = Path(os.getenv("REQUEST_FILE", "data/request.json"))
    status_timeout = float(os.getenv("STATUS_TIMEOUT", "900"))

    if args.once:
        return 0 if run_once(client, request_file, status_timeout) else 1

    tz = ZoneInfo(os.getenv("SCHEDULE_TZ", "Europe/Amsterdam"))
    at = parse_schedule_time(os.getenv("SCHEDULE_TIME", "00:01"))

    if not request_file.exists():
        logger.warning("Request file %s not found yet; it must exist by run time", request_file)

    while True:
        target = next_run(datetime.now(tz), at, tz)
        logger.info("Next booking run at %s", target.isoformat())
        sleep_until(target)
        try:
            run_once(client, request_file, status_timeout)
        except Exception:  # keep the scheduler alive no matter what
            logger.exception("Unexpected error during booking run")


if __name__ == "__main__":
    sys.exit(main())
