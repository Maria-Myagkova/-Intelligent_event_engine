"""Event feed, company history, products and source management endpoints."""
from datetime import datetime, timedelta
import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from backend.app.api.dependencies import demo_request, event_store
from backend.app.api.routes.priority import scoring_directory
from backend.app.domain.models import MSK
from backend.app.services.portfolio import pilot_portfolio
from backend.app.services.synthetic_feed import combined_card, combined_page, synthetic_feed

router = APIRouter()


@router.get("/health")
def health(request: Request):
    if request.app.state.access_enabled:
        return {'ok': True}
    return {"ok": True, "live": request.app.state.live, "companies": sum(c.active for c in request.app.state.store.companies().values())}

@router.get("/api/v1/radar/synthetic/clock")
def synthetic_clock():
    return {"as_of": synthetic_feed(scoring_directory()).as_of}

@router.get("/api/v1/radar/companies")
def companies(request: Request):
    store = event_store(request)
    today = datetime.now(MSK).date()
    with_products = {
        card["inn"] for card in store.events(signals=True, since=(today - timedelta(days=120)).isoformat(), today=today)
        if not card["demo_case"] and card["action"]["products"]
    }
    return {"items": [
        {"company_id": company.inn, "name": company.name, "active": company.active,
         "has_products": company.inn in with_products}
        for company in sorted(store.companies().values(),
                              key=lambda item: (item.inn not in with_products, item.name.casefold(), item.inn))
    ]}

@router.get("/api/v1/radar/companies/{inn}/products")
def company_products(inn: str, request: Request):
    store = event_store(request)
    company = store.companies().get(inn)
    if company is None:
        raise HTTPException(404, "Компания отсутствует в справочнике пилота")
    return pilot_portfolio(store, company, datetime.now(MSK).date())

@router.get("/api/v1/radar/events")
def events(request: Request, lane: str | None = None, event_type: str | None = None,
           signals: bool = False, since: str | None = None, until: str | None = None,
           mode: Literal["real", "synthetic", "mixed"] = "real", query: str = Query("", max_length=80),
           limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    if demo_request(request):
        mode = 'real'
    if mode == "synthetic":
        return synthetic_feed(scoring_directory()).page(
            lane=lane, event_type=event_type, signals=signals, since=since, until=until,
            query=query, offset=offset, limit=limit,
        )
    entries = event_store(request).events(lane, event_type, signals)
    return combined_page(
        synthetic_feed(scoring_directory()) if mode == 'mixed' and os.getenv('RADAR_SCORING_DIR') else None,
        entries, lane=lane, event_type=event_type, signals=signals,
        since=since, until=until, query=query, offset=offset, limit=limit,
    )

@router.get("/api/v1/radar/events/{key}")
def event(key: str, request: Request, mode: Literal["real", "synthetic", "mixed"] = "real"):
    demo = demo_request(request)
    if demo:
        mode = 'real'
    if mode == "synthetic" or (mode == "mixed" and key.startswith("synthetic:")):
        entry = synthetic_feed(scoring_directory()).detail(key)
        if entry is not None and mode == "mixed":
            entry = combined_card(entry)
    else:
        entry = event_store(request).event(key)
    if not entry:
        raise HTTPException(404, "Событие не найдено")
    if 'company_check' in entry:
        entry['company_check']['enabled'] = (
            request.app.state.live and not demo and not entry.get('demo_case')
            and entry['identity']['status'] == 'verified'
        )
    return entry

@router.get("/api/v1/radar/companies/{inn}/history")
def company_history(inn: str, request: Request):
    history = event_store(request).company_history(inn)
    if history is None:
        raise HTTPException(404, 'Компания отсутствует в справочнике действующих МСП пилота')
    return {'items': history}

@router.post("/api/v1/radar/company-checks/{key}", status_code=202)
def refresh_company(key: str, request: Request):
    store = request.app.state.store
    entry = store.event(key)
    if entry is None:
        raise HTTPException(404, 'Событие не найдено')
    if entry['demo_case'] or not request.app.state.live or not entry['inn'] or entry['identity']['status'] != 'verified':
        raise HTTPException(409, 'Для этой карточки обновление источников недоступно')
    queued = store.queue_company_check(entry['inn'], key, force=True)
    request.app.state.scheduler.wake.set()
    return {'queued': queued, 'status': store.event(key)['company_check']['status']}

@router.get("/api/v1/radar/notifications")
def notifications(request: Request):
    return request.app.state.store.notifications()

@router.post("/api/v1/radar/notifications/read")
def read_notifications(request: Request, through: int = Query(ge=1)):
    request.app.state.store.read_notifications(through)
    return {"ok": True}

@router.get("/api/v1/radar/sources")
def sources(request: Request):
    store = request.app.state.store
    jobs = request.app.state.scheduler.jobs
    known = {row["id"]: row for row in store.sources()}
    return {"live": request.app.state.live, "items": [known.get(name, {"id": name, "status": "waiting"}) for name in jobs]}

@router.post("/api/v1/radar/refresh", status_code=202)
def refresh(request: Request):
    if not request.app.state.scheduler.refresh():
        raise HTTPException(409, "Автоматический сбор выключен")
    return {"queued": True}
