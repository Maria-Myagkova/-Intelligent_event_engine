
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
import os
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles

from .domain import MSK
from .ingestion import Collector, Scheduler, add_seeds
from .ml import router as ml_router
from .news_feed import news_digest
from .portfolio import pilot_portfolio
from .priority import router as priority_router, scoring_directory
from .product_recommender import product_recommender
from .public_telegram import NEWS_KIND
from .store import Store
from .synthetic import router as synthetic_router
from .synthetic_feed import combined_card, combined_page, synthetic_feed

ROOT = Path(__file__).resolve().parents[2]

def create_app(folder=None, live=None, seed=True, frontend=None):
    if folder is None:
        folder = Path(os.getenv("MVP_DATA_DIR", ROOT / "data" / "mvp"))
    if live is None:
        live = os.getenv("MVP_LIVE", "1") == "1"

    @asynccontextmanager
    async def lifespan(api):
        product_recommender()
        store = api.state.store = Store(Path(folder))
        if seed:
            add_seeds(store)
        scheduler = api.state.scheduler = Scheduler(Collector(store), int(os.getenv("MVP_POLL_SECONDS", "0")))
        if live:
            scheduler.start()
        try:
            yield
        finally:
            scheduler.close()

    api = FastAPI(title="ПСБ Радар · Пилот робототехники", lifespan=lifespan)

    @api.get("/health")
    def health(request: Request):
        return {"ok": True, "live": live, "companies": sum(c.active for c in request.app.state.store.companies().values())}

    @api.get("/api/v1/radar/synthetic/clock")
    def synthetic_clock():
        return {"as_of": synthetic_feed(scoring_directory()).as_of}

    @api.get("/api/v1/radar/companies")
    def companies(request: Request):
        store = request.app.state.store
        today = datetime.now(MSK).date()
        with_products = {
            card["inn"] for card in store.events(signals=True, since=(today - timedelta(days=120)).isoformat(), today=today)
            if card["action"]["products"]
        }
        return {"items": [
            {"company_id": company.inn, "name": company.name, "active": company.active,
             "has_products": company.inn in with_products}
            for company in sorted(store.companies().values(),
                                  key=lambda item: (item.inn not in with_products, item.name.casefold(), item.inn))
        ]}

    @api.get("/api/v1/radar/companies/{inn}/products")
    def company_products(inn: str, request: Request):
        store = request.app.state.store
        company = store.companies().get(inn)
        if company is None:
            raise HTTPException(404, "Компания отсутствует в справочнике пилота")
        return pilot_portfolio(store, company, datetime.now(MSK).date())

    @api.get("/api/v1/radar/events")
    def events(request: Request, lane: str | None = None, event_type: str | None = None,
               signals: bool = False, since: str | None = None, until: str | None = None,
               mode: Literal["real", "synthetic", "mixed"] = "real", query: str = Query("", max_length=80),
               limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), exclude_news: bool = False):
        if mode == "synthetic":
            return synthetic_feed(scoring_directory()).page(
                lane=lane, event_type=event_type, signals=signals, since=since, until=until,
                query=query, offset=offset, limit=limit,
            )
        entries = request.app.state.store.events(lane, event_type, signals, exclude_news=exclude_news)
        return combined_page(
            synthetic_feed(scoring_directory()) if mode == 'mixed' and os.getenv('RADAR_SCORING_DIR') else None,
            entries, lane=lane, event_type=event_type, signals=signals,
            since=since, until=until, query=query, offset=offset, limit=limit,
        )

    @api.get("/api/v1/radar/news")
    def news(request: Request, inn: str | None = Query(None, pattern=r"^\d{10}(?:\d{2})?$"),
             scope: Literal["company", "market"] | None = None, query: str = Query("", max_length=100),
             limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
        term = query.strip().casefold()
        items = []
        for item in news_digest(request.app.state.store.events(kind=NEWS_KIND)):
            company_inn = item["inn"]
            if inn and company_inn != inn:
                continue
            if scope and scope != ("company" if company_inn else "market"):
                continue
            topic = next((fact["value"] for fact in item["display_facts"] if fact["label"] == "Тема"), "")
            other_channels = [source["name"] for source in item["related_sources"]]
            fields = (item["title"], item["description"], item["source"]["name"], item["subject"],
                      company_inn, topic, *other_channels, *item["related_titles"])
            if not term or any(term in str(value).casefold() for value in fields if value):
                items.append(item)
        return {"items": items[offset:offset + limit], "total": len(items)}

    @api.get("/api/v1/radar/events/{key}")
    def event(key: str, request: Request, mode: Literal["real", "synthetic", "mixed"] = "real"):
        if mode == "synthetic" or (mode == "mixed" and key.startswith("synthetic:")):
            entry = synthetic_feed(scoring_directory()).detail(key)
            if entry is not None and mode == "mixed":
                entry = combined_card(entry)
        else:
            entry = request.app.state.store.event(key)
        if not entry:
            raise HTTPException(404, "Событие не найдено")
        if 'company_check' in entry:
            entry['company_check']['enabled'] = live and entry['identity']['status'] == 'verified'
        return entry

    @api.get("/api/v1/radar/companies/{inn}/history")
    def company_history(inn: str, request: Request):
        history = request.app.state.store.company_history(inn)
        if history is None:
            raise HTTPException(404, 'Компания отсутствует в справочнике действующих МСП пилота')
        return {'items': history}

    @api.post("/api/v1/radar/company-checks/{key}", status_code=202)
    def refresh_company(key: str, request: Request):
        store = request.app.state.store
        entry = store.event(key)
        if entry is None:
            raise HTTPException(404, 'Событие не найдено')
        if not live or not entry['inn'] or entry['identity']['status'] != 'verified':
            raise HTTPException(409, 'Для этой карточки обновление источников недоступно')
        queued = store.queue_company_check(entry['inn'], key, force=True)
        request.app.state.scheduler.wake.set()
        return {'queued': queued, 'status': store.event(key)['company_check']['status']}

    @api.get("/api/v1/radar/notifications")
    def notifications(request: Request):
        return request.app.state.store.notifications()

    @api.post("/api/v1/radar/notifications/read")
    def read_notifications(request: Request, through: int = Query(ge=1)):
        request.app.state.store.read_notifications(through)
        return {"ok": True}

    @api.get("/api/v1/radar/sources")
    def sources(request: Request):
        store = request.app.state.store
        jobs = request.app.state.scheduler.jobs
        known = {row["id"]: row for row in store.sources()}
        return {"live": live, "items": [known.get(name, {"id": name, "status": "waiting"}) for name in jobs]}

    @api.post("/api/v1/radar/refresh", status_code=202)
    def refresh(request: Request):
        if not request.app.state.scheduler.refresh():
            raise HTTPException(409, "Автоматический сбор выключен")
        return {"queued": True}

    api.include_router(priority_router)
    api.include_router(ml_router)
    api.include_router(synthetic_router)

    dist = Path(frontend) if frontend else ROOT / "frontend" / "dist"
    if dist.is_dir():
        api.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return api

app = create_app()
