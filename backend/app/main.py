"""Application factory, lifecycle and frontend hosting."""
from contextlib import asynccontextmanager
from pathlib import Path
import os

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from backend.app.api.router import router
from backend.app.api.routes.access import router as access_router
from backend.app.core.paths import ROOT
from backend.app.core.security import AccessStore, protect_api
from backend.app.ml.product_recommender import product_recommender
from backend.app.repositories.store import Store
from backend.app.services.ingestion import Collector, add_seeds
from backend.app.workers.scheduler import Scheduler


def create_app(folder=None, live=None, seed=True, frontend=None, *, access_enabled=True,
               admin_key=None, secure_cookie=None):
    if folder is None:
        folder = Path(os.getenv("MVP_DATA_DIR", ROOT / "data" / "mvp"))
    if live is None:
        live = os.getenv("MVP_LIVE", "1") == "1"
    if admin_key is None:
        admin_key = os.getenv('RADAR_ADMIN_KEY', '').strip()
    if secure_cookie is None:
        secure_cookie = os.getenv('RADAR_SECURE_COOKIE', '0') == '1'

    @asynccontextmanager
    async def lifespan(api):
        product_recommender()
        store = api.state.store = Store(Path(folder))
        if seed:
            add_seeds(store)
        if access_enabled:
            api.state.access = AccessStore(store, admin_key, secure_cookie)
            api.state.demo_store = Store(Path(folder) / 'demo')
            add_seeds(api.state.demo_store)
        scheduler = api.state.scheduler = Scheduler(Collector(store), int(os.getenv("MVP_POLL_SECONDS", "0")))
        if live:
            scheduler.start()
        try:
            yield
        finally:
            scheduler.close()

    api = FastAPI(title="ПСБ Радар · Пилот робототехники", lifespan=lifespan)
    api.state.live = live
    api.state.access_enabled = access_enabled
    if access_enabled:
        api.middleware('http')(protect_api)
        api.include_router(access_router)

    api.include_router(router)

    dist = Path(frontend) if frontend else ROOT / "frontend" / "dist"
    if dist.is_dir():
        api.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return api

app = create_app()
