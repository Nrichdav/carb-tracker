import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import cgm, config, db, integrations
from .api import router

STATIC = Path(__file__).parent / "static"
logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    tasks = [asyncio.create_task(cgm.cgm_poll_loop()), asyncio.create_task(integrations.nudge_loop())]
    if config.NIGHTSCOUT_URL:
        tasks.append(asyncio.create_task(integrations.nightscout_loop()))
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="Carb Tracker", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)
app.mount("/app", StaticFiles(directory=STATIC / "app", html=True), name="phone")
app.mount("/dashboard", StaticFiles(directory=STATIC / "dashboard", html=True), name="dashboard")


@app.get("/", response_class=HTMLResponse)
def home():
    return (
        "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>Carb Tracker</title>"
        "<body style='font-family:system-ui;max-width:480px;margin:15vh auto;padding:0 20px;line-height:1.6'>"
        "<h1>Carb Tracker</h1><p><a href='/app/'>Open the phone app</a></p>"
        "<p><a href='/dashboard/'>Open the caretaker dashboard</a></p></body>"
    )
