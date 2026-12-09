"""FastAPI service for Padel Booker: JSON API, web UI and the in-app Schedule."""

import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import schedule, store
from .models import BookingPreferences, BookingRequest, RunOutcome, RunTrigger
from .runner import start_run
from .utils import authenticate_user, setup_logging
from .web import router as web_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_logging()
    store.init()
    stop = (
        None if os.getenv("DISABLE_SCHEDULE") == "true" else schedule.start_background()
    )
    yield
    if stop:
        stop.set()


app = FastAPI(title="Padel Booker", version="2.0.0", lifespan=lifespan)
app.include_router(web_router)


@app.get("/health")
async def health_check():
    """Health check endpoint (no auth: used by the container probes)."""
    return {"status": "healthy", "service": "padel-booker"}


# --- Runs API --------------------------------------------------------------------------


class RunRequest(BaseModel):
    dry_run: bool = False


@app.post("/api/runs", dependencies=[Depends(authenticate_user)])
async def create_run(request: Optional[RunRequest] = None):
    """Start a Run from the stored Booking Preferences."""
    prefs = store.get_preferences()
    if prefs is None:
        raise HTTPException(status_code=400, detail="No Booking Preferences saved yet")
    try:
        run_id = start_run(
            RunTrigger.MANUAL.value, prefs, dry_run=(request or RunRequest()).dry_run
        )
    except store.RunInProgress:
        store.record_unstarted_run(
            RunTrigger.MANUAL.value,
            (request or RunRequest()).dry_run,
            RunOutcome.SKIPPED,
            "Skipped: another Run was in progress",
        )
        raise HTTPException(status_code=409, detail="Another Run is in progress")
    return store.get_run(run_id)


@app.get("/api/runs", dependencies=[Depends(authenticate_user)])
async def list_runs(limit: int = 50):
    return store.list_runs(limit=min(limit, 500))


@app.get("/api/runs/{run_id}", dependencies=[Depends(authenticate_user)])
async def get_run(run_id: int):
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.get("/runs/{run_id}/screenshot", dependencies=[Depends(authenticate_user)])
async def run_screenshot(run_id: int):
    run = store.get_run(run_id)
    if run is None or not run.screenshot:
        raise HTTPException(status_code=404, detail="No screenshot for this Run")
    return FileResponse(store.screenshot_dir() / run.screenshot, media_type="image/png")


# --- Legacy API: kept until the homelab CronJob (padel_booker.scheduler --once) is retired ---


@app.post("/api/book", dependencies=[Depends(authenticate_user)])
async def book_court(request: BookingRequest):
    """Deprecated: start a Run from preferences in the request body. Use POST /api/runs."""
    if not os.getenv("BOOKER_USERNAME") or not os.getenv("BOOKER_PASSWORD"):
        raise HTTPException(
            status_code=500,
            detail="BOOKER_USERNAME and BOOKER_PASSWORD environment variables must be set",
        )
    login_url = request.login_url or os.getenv("BOOKING_LOGIN_URL")
    if not login_url:
        raise HTTPException(
            status_code=400,
            detail="login_url must be provided in the request or via BOOKING_LOGIN_URL environment variable",
        )

    # The body may predate today's validation rules, so store it as given.
    prefs = BookingPreferences.model_construct(
        **request.model_dump(exclude={"login_url"}),
        schedule_enabled=False,
        schedule_times=[],
    )
    try:
        run_id = start_run(RunTrigger.LEGACY_API.value, prefs, login_url=login_url)
    except store.RunInProgress:
        raise HTTPException(status_code=400, detail="Booking already in progress")
    run = store.get_run(run_id)
    return {
        "status": "started",
        "message": f"Booking process started for {run.target_date}",
        "started_at": run.started_at,
        "booking_date": run.target_date,
    }


@app.get("/api/status", dependencies=[Depends(authenticate_user)])
async def get_booking_status():
    """Deprecated: the latest Run in the old {running, result, started_at} shape. Use GET /api/runs."""
    runs = store.list_runs(limit=1)
    if not runs:
        return {"running": False, "result": None, "started_at": None}
    run = runs[0]
    if run.status == "running":
        return {"running": True, "result": None, "started_at": run.started_at}
    if run.outcome in (RunOutcome.BOOKED.value, RunOutcome.DRY_RUN_OK.value):
        result = {
            "status": "success",
            "message": run.message,
            "players": run.players,
            "booking_date": run.booking_date,
        }
    else:
        result = {"status": "error", "message": run.message}
    return {"running": False, "result": result, "started_at": run.started_at}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
