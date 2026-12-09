"""FastAPI service for Padel Booker: JSON API, web UI and the in-app Schedule."""

import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import schedule, store
from .models import RunOutcome, RunTrigger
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


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
