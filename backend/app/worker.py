import logging
import time
from datetime import timedelta
from uuid import uuid4
import httpx
from sqlalchemy import func, or_, select
from .config import settings
from .db import SessionLocal
from .extractor import extract
from .models import Document, Event, Notification, utcnow
from .notifications import deliver_one

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('radar.worker')


def process_one():
    token = str(uuid4())
    # One inference across all workers sharing this database (8B / 16 GB profile).
    with SessionLocal() as guard:
        if not guard.scalar(select(func.pg_try_advisory_lock(8052026))):
            return False
        try:
            with SessionLocal.begin() as db:
                doc = db.scalar(select(Document).where(or_(
                    Document.status == 'queued',
                    (Document.status == 'processing') & (Document.lease_until < utcnow()),
                )).order_by(Document.observed_at).with_for_update(skip_locked=True).limit(1))
                if doc is None:
                    return False
                doc.status, doc.lease_token = 'processing', token
                doc.lease_until = utcnow() + timedelta(seconds=settings.worker_lease_seconds)
                doc.attempts += 1
                doc_id, text = doc.id, doc.text

            def heartbeat(index, total):
                with SessionLocal.begin() as db:
                    doc = db.get(Document, doc_id)
                    if doc.lease_token != token:
                        raise RuntimeError('Lease lost')
                    doc.lease_until = utcnow() + timedelta(seconds=settings.worker_lease_seconds)
                    doc.processing_meta = {'current_chunk': index + 1, 'chunks_total': total,
                        'provider': settings.llm_provider,
                        'model': settings.llm_model if settings.llm_provider == 'openai_compatible' else settings.ollama_model}

            try:
                records, meta = extract(text, heartbeat=heartbeat)
                with SessionLocal.begin() as db:
                    doc = db.get(Document, doc_id)
                    if doc.lease_token != token:
                        return False
                    event_ids = []
                    for record in records:
                        candidate = record['candidate']
                        issues = ['Компания и принадлежность к МСП не проверены по реестру',
                                  'Семантика события требует проверки человеком']
                        if candidate['modality'] != 'fact':
                            issues.append('План или предположение: сигнал о произошедшем событии удержан')
                        event = Event(document_id=doc_id, event_type=candidate['event_type'],
                                     inn=candidate['inn']['value'] if candidate['inn'] else None,
                                     company_name=candidate['subject']['value'], modality=candidate['modality'],
                                     facts=candidate, evidence=record['evidence'], issues=issues)
                        db.add(event); db.flush(); event_ids.append(event.id)
                    doc.processing_meta = meta
                    doc.status = 'needs_review' if meta['chunk_errors'] else 'done'
                    doc.error = 'Часть фрагментов не прошла проверку; см. processing_meta' if meta['chunk_errors'] else None
                    doc.lease_until, doc.lease_token = None, None
                    db.add(Notification(document_id=doc_id, payload={'title': doc.title,
                        'events_count': len(records), 'event_ids': event_ids, 'status': doc.status,
                        'verification': 'needs_review', 'model': meta.get('model'),
                        'input_tokens': meta['input_tokens'], 'output_tokens': meta['output_tokens']}))
                log.info('Document %s: %d candidates', doc_id, len(records))
            except Exception as exc:
                log.exception('Document %s failed', doc_id)
                with SessionLocal.begin() as db:
                    doc = db.get(Document, doc_id)
                    if doc.lease_token == token:
                        transient = (isinstance(exc, (httpx.TimeoutException, httpx.NetworkError))
                            or isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in [408, 429, 500, 502, 503, 504])
                        doc.status = 'queued' if transient and doc.attempts < 3 else 'failed'
                        doc.error = str(exc)[:2000]
                        doc.lease_until, doc.lease_token = None, None
                time.sleep(5)
            return True
        finally:
            guard.execute(select(func.pg_advisory_unlock(8052026)))
            guard.commit()


def main():
    log.info('Worker started; provider=%s model=%s', settings.llm_provider,
             settings.llm_model if settings.llm_provider == 'openai_compatible' else settings.ollama_model)
    while True:
        try:
            delivered = deliver_one()
            if not process_one() and not delivered:
                time.sleep(2)
        except KeyboardInterrupt:
            break
        except Exception:
            log.exception('Worker loop failed; retry in 5 seconds')
            time.sleep(5)


if __name__ == '__main__':
    main()
