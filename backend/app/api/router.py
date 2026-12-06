"""Assemble the public HTTP API without starting background work."""
from fastapi import APIRouter
from backend.app.api.routes import ml, priority, radar, synthetic

router = APIRouter()
router.include_router(radar.router)
router.include_router(priority.router)
router.include_router(ml.router)
router.include_router(synthetic.router)
