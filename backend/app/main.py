from pathlib import Path
from datetime import date
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from .config import settings
from .db import get_db
from .documents import MAX_BYTES, content_hash, normalize, parse_file
from .models import Document, Event, Feedback, Notification, WebhookReceipt, SourceRecord, utcnow
from .schemas import DocumentInput, FeedbackInput
from .llm import model_status
from .ingestion.api import router as ingestion_router
from .ingestion.repository import current_registry, resolution
from .radar_api import router as radar_router
from .notifications import signature
import time
import hmac
import json
from uuid import UUID
from starlette.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from uuid import uuid4

app = FastAPI(title='ПСБ Радар — модуль извлечения', version='0.1.0')
app.include_router(ingestion_router)
app.include_router(radar_router)
app.add_middleware(CORSMiddleware, allow_origins=['http://localhost:5173', 'http://127.0.0.1:5173'],
                   allow_methods=['GET', 'POST'], allow_headers=['Content-Type'])


@app.middleware('http')
async def request_context(request: Request, call_next):
    request.state.correlation_id = str(uuid4())
    response = await call_next(request)
    response.headers['X-Correlation-ID'] = request.state.correlation_id
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={'detail': exc.detail,
        'error': {'code': f'HTTP_{exc.status_code}', 'message': exc.detail},
        'correlation_id': getattr(request.state, 'correlation_id', None)})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    fields = [{'loc': e['loc'], 'msg': e['msg'], 'type': e['type']} for e in exc.errors()]
    return JSONResponse(status_code=422, content={'detail': 'Проверьте поля запроса',
        'error': {'code': 'VALIDATION_ERROR', 'message': 'Проверьте поля запроса', 'fields': fields},
        'correlation_id': getattr(request.state, 'correlation_id', None)})


def serialize(model):
    return {column.name: getattr(model, column.name) for column in model.__table__.columns}


def event_output(event, doc, db):
    refs = db.scalars(select(SourceRecord).where(SourceRecord.document_id == doc.id)
                      .order_by(SourceRecord.observed_at.desc(), SourceRecord.id)).all()
    source_refs = [{'id': r.id, 'source_id': r.source_id, 'kind': r.kind,
        'external_id': r.external_id, 'revision': r.revision, 'source_version': r.source_version,
        'source_url': r.source_url, 'published_at': r.published_at, 'observed_at': r.observed_at,
        'published_at_precision': r.facts.get('publication_date_precision'),
        'source_as_of': r.source_as_of, 'initial_snapshot': r.initial_snapshot,
        'related_external_id': r.facts.get('related_external_id'), 'inn': r.inn} for r in refs]
    primary = next((r for r in refs if r.source_id == doc.source_id and r.source_version == doc.source_version), None)
    primary = primary or next(iter(refs), None)
    event_day = (event.facts.get('event_date') or event.facts.get('source_as_of') or {}).get('value')
    return {**serialize(event), 'description': event.facts.get('event_quote'),
            'document_title': primary.title if primary else doc.title,
            'source_id': primary.source_id if primary else doc.source_id,
            'source_url': primary.source_url if primary else doc.source_url,
            'published_at': primary.published_at if primary else doc.published_at,
            'published_at_precision': primary.facts.get('publication_date_precision') if primary else None,
            'source_as_of': event.facts.get('source_as_of'),
            'extraction_version': doc.processing_meta.get('prompt_version'),
            'extraction_model': doc.processing_meta.get('model'), 'source_records': source_refs,
            'company_registry_match': resolution(db, inn=event.inn, as_of=date.fromisoformat(event_day) if event_day else None)
            if event.inn else None}


def save_document(payload: DocumentInput, db: Session, raw_path=None):
    normalized = normalize(payload.text)
    if len(normalized) < 20:
        raise HTTPException(422, 'Нужно хотя бы 20 символов текста')
    digest = content_hash(normalized)
    prior = db.scalar(select(Document).where(Document.content_hash == digest))
    if prior:
        return {**serialize(prior), 'duplicate': True}
    fields = payload.model_dump(exclude={'text', 'source_url'})
    doc = Document(**fields, text=normalized, source_url=str(payload.source_url) if payload.source_url else None,
                   content_hash=digest, raw_path=raw_path)
    db.add(doc)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.scalar(select(Document).where(Document.content_hash == digest))
        if prior:
            return {**serialize(prior), 'duplicate': True}
        raise
    db.refresh(doc)
    return {**serialize(doc), 'duplicate': False}


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/ready')
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text('SELECT 1 FROM documents LIMIT 0'))
    except Exception as exc:
        raise HTTPException(503, 'PostgreSQL или миграции недоступны') from exc
    return {'status': 'ready'}


_model_cache = {'at': 0, 'value': None}


@app.get('/api/v1/system')
def system(db: Session = Depends(get_db)):
    if time.monotonic() - _model_cache['at'] > 30 or _model_cache['value'] is None:
        _model_cache.update(at=time.monotonic(), value=model_status())
    stats = {key: db.scalar(select(func.count()).select_from(model)) for key, model in [('documents', Document), ('events', Event)]}
    stats['queued'] = db.scalar(select(func.count()).select_from(Document).where(Document.status.in_(['queued', 'processing'])))
    stats['unread_notifications'] = db.scalar(select(func.count()).select_from(Notification).where(Notification.read_at.is_(None)))
    release = current_registry(db)
    stats['source_records'] = db.scalar(select(func.count()).select_from(SourceRecord))
    return {'llm': _model_cache['value'], 'stats': stats,
            'mode': settings.llm_provider, 'registry_connected': release is not None,
            'registry': {'as_of': release.as_of, 'companies': release.companies_read,
                'scope': 'full' if release.files_read == release.files_total else 'sample'} if release else None}


@app.post('/api/v1/documents', status_code=202)
def create_document(payload: DocumentInput, db: Session = Depends(get_db)):
    return save_document(payload, db)


@app.post('/api/v1/documents/upload', status_code=202)
async def upload_document(file: UploadFile = File(...), source_url: str = Form(''), db: Session = Depends(get_db)):
    content = await file.read(MAX_BYTES + 1)
    try:
        parsed = await run_in_threadpool(parse_file, file.filename or '', content)
        payload = DocumentInput(title=(file.filename or 'Документ')[:250], text=parsed, source_url=source_url or None)
    except Exception as exc:
        raise HTTPException(422, str(exc)[:500]) from exc
    digest = content_hash(parsed)
    folder = Path(settings.upload_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (digest + Path(file.filename or '').suffix.lower())
    path.write_bytes(content)
    return save_document(payload, db, str(path))


@app.get('/api/v1/documents')
def documents(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    docs = db.scalars(select(Document).order_by(desc(Document.observed_at), Document.id).limit(limit)).all()
    return [{k: v for k, v in serialize(d).items() if k not in ['text', 'raw_path']} for d in docs]


@app.get('/api/v1/documents/{document_id}')
def document(document_id: str, db: Session = Depends(get_db)):
    doc = db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, 'Документ не найден')
    return serialize(doc)


@app.post('/api/v1/documents/{document_id}/retry', status_code=202)
def retry(document_id: str, db: Session = Depends(get_db)):
    doc = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
    if not doc:
        raise HTTPException(404, 'Документ не найден')
    if doc.status not in ['failed', 'needs_review']:
        raise HTTPException(409, 'Повтор доступен только после ошибки или неудачной проверки')
    # A retry replaces partial candidates atomically before re-queuing.
    from sqlalchemy import delete
    db.execute(delete(Event).where(Event.document_id == doc.id))
    doc.status, doc.error, doc.attempts = 'queued', None, 0
    doc.retry_at = None
    doc.processing_meta = {}
    db.commit()
    return {'id': doc.id, 'status': doc.status}


@app.get('/api/v1/events')
def events(event_type: str | None = None, inn: str | None = None, document_id: str | None = None,
           modality: str | None = None, source_id: str | None = Query(None, max_length=100),
           limit: int = Query(50, ge=1, le=200),
           offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    query = select(Event)
    for name, value in [('event_type', event_type), ('inn', inn), ('document_id', document_id), ('modality', modality)]:
        if value:
            query = query.where(getattr(Event, name) == value)
    if source_id:
        query = query.where(
            select(Document.id).where(Document.id == Event.document_id, Document.source_id == source_id).correlate(Event).exists()
            | select(SourceRecord.id).where(SourceRecord.document_id == Event.document_id, SourceRecord.source_id == source_id).exists()
        )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = db.execute(query.add_columns(Document).join(Document, Document.id == Event.document_id)
        .order_by(desc(Event.observed_at), Event.id).offset(offset).limit(limit)).all()
    return {'items': [event_output(e, d, db) for e, d in items], 'total': total, 'limit': limit, 'offset': offset}


@app.get('/api/v1/events/{event_id}')
def event(event_id: str, db: Session = Depends(get_db)):
    item = db.get(Event, event_id)
    if not item:
        raise HTTPException(404, 'Событие не найдено')
    return {**event_output(item, db.get(Document, item.document_id), db),
        'feedback': [serialize(f) for f in db.scalars(select(Feedback).where(Feedback.event_id == event_id)
            .order_by(desc(Feedback.created_at))).all()]}


@app.post('/api/v1/events/{event_id}/feedback', status_code=201)
def feedback(event_id: str, payload: FeedbackInput, db: Session = Depends(get_db)):
    if not db.get(Event, event_id):
        raise HTTPException(404, 'Событие не найдено')
    item = Feedback(event_id=event_id, **payload.model_dump())
    db.add(item); db.commit(); db.refresh(item)
    return serialize(item)


@app.get('/api/v1/notifications')
def notifications(limit: int = Query(30, ge=1, le=200), db: Session = Depends(get_db)):
    return [serialize(n) for n in db.scalars(select(Notification).order_by(desc(Notification.created_at)).limit(limit)).all()]


@app.post('/api/v1/notifications/{notification_id}/read')
def read_notification(notification_id: str, db: Session = Depends(get_db)):
    item = db.get(Notification, notification_id)
    if not item:
        raise HTTPException(404, 'Уведомление не найдено')
    item.read_at = item.read_at or utcnow(); db.commit()
    return {'id': item.id, 'read_at': item.read_at}


@app.post('/api/v1/webhook-receiver')
async def webhook_receiver(request: Request, db: Session = Depends(get_db)):
    if not settings.notification_webhook_secret.get_secret_value():
        raise HTTPException(503, 'Тестовый получатель не настроен')
    body = await request.body()
    if len(body) > 1024 * 1024:
        raise HTTPException(413, 'Слишком большой payload')
    if not hmac.compare_digest(request.headers.get('X-Radar-Signature', ''), signature(body)):
        raise HTTPException(401, 'Неверная подпись уведомления')
    try:
        payload = json.loads(body)
        notification_id = str(UUID(payload['notification_id']))
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, 'Неверный формат уведомления') from exc
    duplicate = db.get(WebhookReceipt, notification_id) is not None
    if not duplicate:
        db.add(WebhookReceipt(notification_id=notification_id, payload=payload))
        try:
            db.commit()
        except IntegrityError:
            db.rollback(); duplicate = True
    return {'notification_id': notification_id, 'duplicate': duplicate, 'received': True}
