"""Experimental company ranking from dated evidence and the PSB early-signals bundle."""

from datetime import date, datetime, timedelta
from functools import lru_cache
import logging
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .ingestion.fns import MOSCOW
from .ingestion.repository import resolution
from .models import DebtBalance, DebtRelease
from .verification import valid_inn

router = APIRouter(prefix='/api/v1/radar', tags=['Experimental priority'])
log = logging.getLogger(__name__)
inference_lock = Lock()

TriggerId = Annotated[str, Field(pattern=r'^T(?:00[1-9]|0[1-9][0-9]|10[0-9]|11[0-3])$')]
EvidenceId = Annotated[str, Field(min_length=1, max_length=250)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class ScoringFeatures(InputModel):
    company_age_years: float | None = None
    annual_revenue_rub: float | None = None
    revenue_yoy: float | None = None
    tax_debt_to_revenue: float | None = None
    current_ratio: float | None = None
    orders_yoy: float | None = None
    employees_yoy: float | None = None
    open_project_count: float | None = None
    own_funds_share: float | None = None
    budget_gap_share: float | None = None


class Observation(InputModel):
    trigger_id: TriggerId
    verified: bool = False
    event_date: date
    available_at: date
    origin_id: EvidenceId | None = None
    project_id: EvidenceId | None = None


class NewsItem(InputModel):
    text: str = Field(min_length=1, max_length=20_000)
    published_at: date
    available_at: date
    origin_id: EvidenceId | None = None
    project_id: EvidenceId | None = None


class ScoringCase(InputModel):
    company_id: EvidenceId
    as_of: date
    identity_verified: bool = False
    provenance: EvidenceId | None = None
    sector: Literal['robotics', 'automation', 'components', 'service', 'medtech', 'other'] = 'other'
    features: ScoringFeatures = Field(default_factory=ScoringFeatures)
    covered_triggers: list[TriggerId] = Field(default_factory=list, max_length=113)
    observations: list[Observation] = Field(default_factory=list, max_length=500)
    news: list[NewsItem] = Field(default_factory=list, max_length=30)
    funding_already_confirmed: bool = False


@lru_cache(maxsize=1)
def load_scorer(directory: str):
    from psb_signals.score import Scorer

    return Scorer(Path(directory))


def scoring_directory() -> str:
    if not settings.radar_scoring_dir:
        raise HTTPException(503, 'Экспериментальный скоринг не настроен')
    return settings.radar_scoring_dir


def calculate(case: ScoringCase, directory: str, provenance: str):
    payload = case.model_dump(mode='json', exclude_none=True)
    payload['provenance'] = provenance
    with inference_lock:
        try:
            scorer = load_scorer(directory)
        except Exception as exc:
            log.error('Could not load the configured early-signals bundle (%s)', type(exc).__name__)
            raise HTTPException(503, 'Пакет экспериментального скоринга недоступен') from exc
        result = scorer.score(payload)

    if case.provenance is not None:
        result['input_provenance'] = case.provenance
    for priority in result['priority'].values():
        available = priority['covered_triggers'] > 0
        priority['status'] = 'experimental' if available else 'insufficient_data'
        if not available:
            priority['score_1_100'] = None
    return result


@router.post('/priority/preview')
def preview_priority(case: ScoringCase, directory: str = Depends(scoring_directory)):
    """Evaluate an explicitly supplied scenario without saving it or updating the radar queue."""
    return calculate(case, directory, 'submitted_preview')


def latest_debt_release(db: Session, as_of: date, before: date | None = None):
    query = select(DebtRelease).where(
        DebtRelease.as_of <= as_of, DebtRelease.published_on <= as_of, DebtRelease.records_read > 0,
    )
    if before is not None:
        query = query.where(DebtRelease.as_of < before)
    return db.scalar(query.order_by(
        DebtRelease.as_of.desc(), DebtRelease.published_on.desc(), DebtRelease.fingerprint,
    ).limit(1))


def tax_observations(db: Session, inn: str, as_of: date):
    current = latest_debt_release(db, as_of)
    if current is None or as_of - current.published_on > timedelta(days=90):
        return [], []
    previous = latest_debt_release(db, as_of, before=current.as_of)
    if previous is None:
        return [], []

    balance = db.get(DebtBalance, (current.id, inn))
    prior_balance = db.get(DebtBalance, (previous.id, inn))
    if balance is None or balance.total_kopecks <= 0:
        return [], []
    # Absence from the earlier complete publication confirms appearance in the release, not a prior zero.
    if prior_balance is None:
        trigger_id = 'T001'
    elif balance.total_kopecks > prior_balance.total_kopecks:
        trigger_id = 'T002'
    else:
        return [], []

    observation = Observation(
        trigger_id=trigger_id, verified=True, event_date=current.published_on,
        available_at=current.published_on, origin_id=f'fns_debt:{current.id}',
    )
    evidence = [
        {'source_url': release.source_url, 'snapshot_date': release.as_of, 'published_on': release.published_on,
         'published_balance_kopecks': position.total_kopecks if position else None,
         'xml_file': position.xml_file if position else None, 'record_id': position.record_id if position else None}
        for release, position in ((current, balance), (previous, prior_balance))
    ]
    return [observation], evidence


@router.get('/companies/{inn}/priority')
def company_priority(
    inn: Annotated[str, PathParam(pattern=r'^(?:[0-9]{10}|[0-9]{12})$')],
    directory: str = Depends(scoring_directory),
    db: Session = Depends(get_db),
):
    if not valid_inn(inn):
        raise HTTPException(422, 'Некорректный ИНН')
    as_of = datetime.now(MOSCOW).date()
    identity = resolution(db, inn=inn, as_of=as_of)
    verified = identity['status'] == 'resolved' and identity['registry_as_of'] <= as_of
    observations, evidence = tax_observations(db, inn, as_of) if verified else ([], [])
    case = ScoringCase(company_id=inn, as_of=as_of, identity_verified=verified, observations=observations)
    result = calculate(case, directory, 'fns_confirmed_observations')
    result['evidence'] = evidence
    return result
