# 🎾 padel-booker

[![CI](https://github.com/CICDamen/padel-booker/actions/workflows/test.yml/badge.svg)](https://github.com/CICDamen/padel-booker/actions/workflows/test.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)

Books padel courts at Sportclub Houten automatically, with a small web UI to edit what it books, start a Run by
hand and look back at past Runs. FastAPI, Selenium (headless Chromium) and SQLite, in one container.

The vocabulary (Booking Preferences, Run, Dry Run, Skip Rules, ...) is defined in [GLOSSARY.md](GLOSSARY.md).
Why the app schedules itself instead of using a CronJob: [docs/adr/0001-in-app-schedule.md](docs/adr/0001-in-app-schedule.md).

---

## 🚀 Features

- **Web UI**: edit the Booking Preferences, "Run now" or "Dry run now", and browse Run history filtered by period,
  outcome and trigger, with each Run's outcome and log
- **28 days of Run history**: older Runs are deleted daily, so the database stays small
- **In-app Schedule**: one or more daily times in Europe/Amsterdam; a time missed while the app was down still runs
  within 15 minutes, later it is recorded as missed
- **One Run at a time**, enforced by the database; a Run that can't start is recorded as skipped
- **Never books a date twice**: dates this app already booked are skipped
- **Smart slot fallback**: tries the Target Date first, then earlier valid days, never before today
- **Skip Rules**: the weekend (Saturday and Sunday), specific dates, and weekdays limited to a date range
- Player rotation when the club refuses a player
- Basic auth on everything except `/health`

---

## 📦 Project Structure

```
padel-booker/
├── src/padel_booker/
│   ├── api.py               # FastAPI app: JSON API, lifespan (store + Schedule)
│   ├── web.py               # Web UI routes and the preferences form
│   ├── templates/           # Jinja2 templates for the UI
│   ├── runner.py            # Starts and executes Runs (log capture, outcomes)
│   ├── schedule.py          # In-app Schedule thread
│   ├── store.py             # SQLite: Booking Preferences and Run history
│   ├── clock.py             # Europe/Amsterdam "now" and "today"
│   ├── booker.py            # Selenium booking flow
│   ├── navigation_strategy.py
│   ├── models.py            # Pydantic models
│   ├── utils.py             # Driver setup, logging, auth
│   └── exceptions.py
├── GLOSSARY.md
├── docs/adr/
├── Dockerfile
└── docker-compose.yml       # One service plus a data volume, for self-hosting
```

---

## ⚙️ Running it

### 🐳 docker compose (home server)

```bash
cp .env.example .env        # fill in credentials
docker compose up -d --build
```

Open `http://localhost:8080`, log in with `API_USERNAME` / `API_PASSWORD`, fill in **Preferences**, try **Dry run
now**, then tick **Run automatically**. Set `ENABLE_BOOKING=true` in `.env` once dry runs look right. Preferences and
Run history live in `./data` (SQLite), so they survive rebuilds.

The server's clock must be accurate (NTP): the club opens slots at midnight.

### ☸️ Kubernetes

Deployed on the homelab k3s cluster from `cicdamen-infra/homelab-k3s` (`workloads/padel-booker`). Requirements:
exactly **1 replica** with the `Recreate` strategy, a small ReadWriteOnce volume at `DATA_DIR`, about 1.5 GiB of
memory for Chromium, and the Secret with the variables below.

### 🐍 Local development

```bash
uv sync
DATA_DIR=./data API_USERNAME=admin API_PASSWORD=secret uv run uvicorn src.padel_booker.api:app --port 8080
```

---

## 🛠️ Configuration (Deployment Config)

Environment variables hold everything that is not a Booking Preference. Booking Preferences are edited in the UI.

| Variable | Required | Default | Description |
|---|---|---|---|
| `API_USERNAME` / `API_PASSWORD` | ✅ | — | Basic auth for the UI and the API |
| `BOOKER_USERNAME` / `BOOKER_PASSWORD` | ✅ | — | Club account login |
| `BOOKING_LOGIN_URL` | ✅ | — | Booking site login URL |
| `CHROMEDRIVER_PATH` | ✅ | `/usr/bin/chromedriver` in the image | ChromeDriver binary |
| `DATA_DIR` | — | `data` | Where the SQLite database lives |
| `ENABLE_BOOKING` | — | `false` | Global safety switch: anything but `true` forces every Run to be a Dry Run |
| `MAX_BOOKING_ATTEMPTS` | — | `2` | Attempts when the club refuses a player |
| `CHROME_OPTIONS` | — | `--headless --no-sandbox --disable-dev-shm-usage` | Space-separated Chrome flags |
| `DISABLE_SCHEDULE` | — | — | `true` keeps the Schedule thread from starting (debugging) |

---

## 📡 API

Basic auth on everything except `/health`.

| Endpoint | Description |
|---|---|
| `GET /health` | Liveness, no auth |
| `POST /api/runs` | Start a Run from the stored Booking Preferences. Optional body `{"dry_run": true}`. `409` if a Run is in progress, `400` if no preferences are saved |
| `GET /api/runs?limit=50` | Run history, newest first |
| `GET /api/runs/{id}` | One Run, including its preferences snapshot and log |

```bash
curl -u admin:secret -X POST http://localhost:8080/api/runs -H 'Content-Type: application/json' -d '{"dry_run": true}'
curl -u admin:secret http://localhost:8080/api/runs?limit=5
```

---

## 🧪 Testing

The project uses pytest with comprehensive test coverage across all modules.

### Test Summary

- **Unit tests** (`-m unit`): fast, no browser, everything mocked
- **2 integration tests** (`-m integration`): real browser and club credentials

### Running Tests

**Run all tests:**
```bash
uv run pytest
```

**Run only unit tests (fast, no browser needed):**
```bash
uv run pytest -m unit
```

**Run only integration tests (requires browser and credentials):**
```bash
uv run pytest -m integration
```

**Run with verbose output:**
```bash
uv run pytest -v
```

**Run specific test file:**
```bash
uv run pytest tests/test_api.py
uv run pytest tests/test_booker.py
uv run pytest tests/test_utils.py
```

### Test Structure

```
tests/
├── __init__.py
├── conftest.py                           # Pytest fixtures and configuration
├── test_api.py                           # JSON API
├── test_web.py                           # Web UI pages and the preferences form
├── test_runner.py                        # Executing a Run against a mocked browser
├── test_schedule.py                      # In-app Schedule (grace, missed, skipped)
├── test_store.py                         # SQLite store
├── test_booker.py                        # PadelBooker (slot search, players, skip rules)
├── test_navigation_strategy.py           # Calendar navigation
├── test_models.py                        # Pydantic models
├── test_utils.py                         # Driver setup, logging, auth
└── test_integration_booking_flow.py      # Real browser + credentials
```

### Integration Tests

Integration tests require:
- Real browser (ChromeDriver)
- Valid credentials (BOOKER_USERNAME, BOOKER_PASSWORD)
- Network access to booking website

**What they test:**
- `test_full_booking_flow_without_confirmation`: Tests the complete booking flow (login → navigate → find slot → select players → reach confirmation) **without** clicking the final "Bevestigen" button, so no actual booking is made
- `test_booking_flow_with_fallback_dates`: Tests the forward/backward day search functionality (avoiding the weekend) with real website interaction

**Note**: Integration tests will be skipped if credentials are not provided.

### Test Coverage by Module

- **api.py / web.py**: authentication, Runs API, UI pages, preferences form parsing
- **runner.py**: Run outcomes, Dry Run, log capture, already-booked dates skipped
- **schedule.py**: Schedule times, grace window, missed and skipped Runs, DST
- **store.py**: one-Run-at-a-time guard, one Run per Schedule time, retention
- **booker.py**: slot finding, player selection, backwards day search, skip rules
- **models.py**: preference validation
- **navigation_strategy.py**: desktop calendar navigation, Dutch month names

### Configuration

Pytest configuration is in `pyproject.toml` under `[tool.pytest.ini_options]`.

Test markers:
- `@pytest.mark.unit` - Fast tests with mocks (no browser)
- `@pytest.mark.integration` - Full tests with real browser
- `@pytest.mark.slow` - Long-running tests

### Running Tests in Docker

```bash
docker run --rm \
  -v "$(pwd)/tests:/app/tests" \
  -v "$(pwd)/pyproject.toml:/app/pyproject.toml" \
  -e BOOKER_USERNAME="your_username" \
  -e BOOKER_PASSWORD="your_password" \
  -e CHROMEDRIVER_PATH="/usr/bin/chromedriver" \
  padel-booker \
  uv run pytest
```

---

## 🔄 CI/CD

The project uses GitHub Actions for continuous integration and deployment.

### Workflows

**Docker Build & Test Workflow** (runs on PRs):
- **Build**: Verify Docker image builds successfully
- **Import Test**: Verify Python imports work correctly
- **Unit Tests**: Fast tests without browser (59 tests, ~2.3s)
- **Integration Tests**: Full browser tests (2 tests, if credentials configured)
- **Test Summary**: Aggregated results

### Required Secrets

For integration tests to run in CI, configure these GitHub secrets:
- `BOOKER_USERNAME`: Booking platform username
- `BOOKER_PASSWORD`: Booking platform password

**Note**: Integration tests are automatically skipped if:
- Credentials are not configured
- No integration tests exist in the test suite

### Branch Protection

Recommended branch protection rules for `main`:
- ✅ Require pull request reviews
- ✅ Require status checks (CI, Docker Build)
- ✅ Require branches to be up to date

---

## 🤝 Contributing

Pull requests and suggestions are welcome! Please open an issue to discuss your ideas or report bugs.

**All PRs will automatically run:**
- Docker build verification
- Import tests
- Unit tests (59 tests)
- Integration tests (2 tests, if credentials configured)

---

## 📜 License

This project is licensed under the MIT License:

```
MIT License

Copyright (c) 2025 Casper Damen

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

