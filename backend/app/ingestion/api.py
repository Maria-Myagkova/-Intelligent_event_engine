"""Read-only handoff APIs for extraction and product rules."""
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..documents import content_hash
from ..config import settings
from ..models import SourceRecord, SourceState
from .feeds import address_key
from .repository import resolution
from .runner import SOURCES

router = APIRouter(prefix='/api/v1')
LABELS = {
    'sme_registry': 'Реестр МСП ФНС', 'fns_debt': 'Задолженность ФНС',
    'eis': 'ЕИС через СпросРадар', 'trudvsem': 'Работа России',
    'ria': 'РИА Новости', 'ervk': 'Реестр уведомлений ЕРВК',
    'corp_msp': 'Пресс-релизы Корпорации МСП',
    'entity_enrichment': 'Сверка юрлиц и реестра МСП',
    'rbc': 'РБК — полные тексты RSS',
    'fns_income': 'Доходы и расходы ФНС',
}


@router.get('/sources/status')
def source_status(db: Session = Depends(get_db)):
    states = {state.source_id: state for state in db.scalars(select(SourceState))}
    counts = {source: (rows, documents) for source, rows, documents in db.execute(
        select(SourceRecord.source_id, func.count(), func.count(func.distinct(SourceRecord.document_id)))
        .group_by(SourceRecord.source_id))}
    result = [{'id': 'manual_upload', 'status': 'available', 'automatic': False,
               'description': 'Ручная загрузка файлов и приём нормализованного текста через API'}]
    for source, (interval, url) in SOURCES.items():
        state = states.get(source)
        coverage = state.coverage if state else {}
        if state and state.error:
            status = 'error'
        elif not interval:
            status = 'manual'
        elif not state or not state.last_success_at:
            status = 'pending'
        elif (coverage.get('failed_articles') or coverage.get('invalid_items') or coverage.get('invalid_cards') or coverage.get('invalid_notices')
              or coverage.get('truncated') or coverage.get('pages_complete') is False
              or coverage.get('contract_details_available') is False
              or coverage.get('source_updates_delayed') is True
              or coverage.get('comparison', '').startswith('waiting')):
            status = 'partial'
        else:
            status = 'available'
        enabled = source in {s.strip() for s in settings.source_enabled.split(',')}
        result.append({
            'id': source, 'description': LABELS[source], 'status': status, 'url': url, 'automatic': bool(interval),
            'poll_interval_seconds': interval or None, 'coverage': coverage,
            'scheduler_enabled': enabled if interval else False,
            'records_count': counts.get(source, (0, 0))[0],
            'llm_documents_count': counts.get(source, (0, 0))[1],
            'last_success_at': state.last_success_at if state else None,
            'last_attempt_at': state.last_attempt_at if state else None,
            'next_run_at': state.next_run_at if state else None,
            'error': state.error if state else None,
        })
    enrichment_enabled = 'entity_enrichment' in {source.strip() for source in settings.source_enabled.split(',')}
    for source, label, url in (
        ('egrul', 'ЕГРЮЛ/ЕГРИП — проверка реквизитов по запросу', 'https://egrul.nalog.ru/'),
        ('sme_lookup', 'Публичная сверка статуса МСП по ИНН', 'https://rmsp.nalog.ru/search.html'),
        ('company_requisites', 'Реквизиты с настроенных официальных сайтов', None),
    ):
        last = db.scalar(select(func.max(SourceRecord.observed_at)).where(SourceRecord.source_id == source))
        result.append({'id': source, 'description': label, 'url': url,
            'status': 'available' if last else 'on_demand', 'automatic': True,
            'mode': 'on_demand', 'poll_interval_seconds': None, 'scheduler_enabled': enrichment_enabled,
            'records_count': counts.get(source, (0, 0))[0], 'llm_documents_count': 0,
            'last_success_at': last, 'last_attempt_at': None, 'next_run_at': None, 'error': None, 'coverage': {}})
    return result


@router.get('/companies/resolve')
def resolve_company(
    inn: str | None = Query(None, max_length=12), name: str | None = Query(None, max_length=250),
    region_code: str | None = Query(None, pattern=r'^[0-9]{2,3}$'),
    ogrn: str | None = Query(None, pattern=r'^[0-9]{13}([0-9]{2})?$'),
    as_of: date | None = None, db: Session = Depends(get_db),
):
    return resolution(db, inn=inn, name=name, region_code=region_code, ogrn=ogrn, as_of=as_of)


@router.get('/sources/ervk/lookup')
def lookup_notice(city: str = Query(min_length=1, max_length=150),
                  address: str = Query(min_length=1, max_length=300), db: Session = Depends(get_db)):
    latest = latest_records().where(SourceRecord.source_id == 'ervk')
    matches = db.scalars(latest.where(SourceRecord.facts['address_key'].as_string() == address_key(city, address))).all()
    inns = {row.inn for row in matches}
    status = 'matched' if len(inns) == 1 else 'ambiguous' if inns else 'not_found'
    return {'status': status, 'notices': [row.facts for row in matches],
            'company_resolution': resolution(db, inn=next(iter(inns))) if status == 'matched' else None}


def latest_records():
    record = SourceRecord.__table__.alias('newer')
    return select(SourceRecord).where(~select(record.c.id).where(
        record.c.source_id == SourceRecord.source_id, record.c.external_id == SourceRecord.external_id,
        record.c.revision > SourceRecord.revision,
    ).exists())


def record_output(db, row, detail=False):
    observed_event = {
        'tax_debt': 'tax_debt', 'vacancy_observed': 'vacancy_observed',
        'procurement_notice': 'procurement_notice', 'business_activity_notice': 'business_activity_notice',
        'procurement_contract': 'contract_signed' if row.facts.get('signed_on') else 'procurement_contract',
    }.get(row.kind)
    response = {
        'id': row.id, 'source_id': row.source_id, 'external_id': row.external_id, 'revision': row.revision,
        'source_version': row.source_version, 'content_hash': content_hash(row.text), 'kind': row.kind, 'inn': row.inn, 'title': row.title,
        'source_url': row.source_url, 'fetch_url': row.fetch_url, 'mime_type': row.mime_type,
        'published_at': row.published_at, 'published_at_precision': row.facts.get('publication_date_precision'),
        'source_as_of': row.source_as_of, 'observed_at': row.observed_at,
        'initial_snapshot': row.initial_snapshot, 'facts': row.facts,
        'document_id': row.document_id,
        'observed_event_type': observed_event,
        'description': row.text if observed_event else None,
    }
    if detail:
        response.update(text=row.text, raw=row.raw)
    if row.inn:
        ogrn = row.facts.get('company_ogrn') or row.facts.get('ogrn')
        event_day = row.facts.get('signed_on') or row.facts.get('created_on')
        registry_day = date.fromisoformat(event_day) if event_day else row.source_as_of
        response['company_resolution'] = resolution(db, inn=row.inn, ogrn=ogrn, as_of=registry_day)
    else:
        response['company_resolution'] = {'status': 'unresolved', 'reason': 'no_authoritative_inn', 'company': None}
    return response


@router.get('/source-records')
def list_source_records(
    source_id: str | None = Query(None, max_length=40),
    inn: str | None = Query(None, max_length=12),
    document_id: str | None = Query(None, max_length=36),
    kind: str | None = Query(None, max_length=50),
    since: datetime | None = None,
    current_only: bool = True,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    if since is not None and since.tzinfo is None:
        raise HTTPException(422, 'since requires a timezone')
    query = latest_records() if current_only else select(SourceRecord)
    for column, value in (
        (SourceRecord.source_id, source_id), (SourceRecord.inn, inn),
        (SourceRecord.kind, kind), (SourceRecord.document_id, document_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if since is not None:
        query = query.where(SourceRecord.observed_at >= since)
    rows = db.scalars(query.order_by(SourceRecord.observed_at.desc(), SourceRecord.id.desc()).limit(limit).offset(offset))
    return {'items': [record_output(db, row) for row in rows], 'limit': limit, 'offset': offset,
            'total': db.scalar(select(func.count()).select_from(query.subquery()))}


@router.get('/source-records/{record_id}')
def get_source_record(record_id: str, db: Session = Depends(get_db)):
    row = db.get(SourceRecord, record_id)
    if row is None:
        raise HTTPException(404, 'Запись источника не найдена')
    return record_output(db, row, detail=True)
