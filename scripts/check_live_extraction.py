"""Verify source → work queue → events without uploading any sample documents."""
import argparse
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx


def check(client, source_id, since, min_completed=None):
    def get(path, **params):
        return client.get(path, params=params).raise_for_status().json()

    source = next((row for row in get('/api/v1/sources/status') if row['id'] == source_id), None)
    if not source or not source['scheduler_enabled']:
        raise RuntimeError(f'{source_id}: automatic polling is disabled')
    if source['error']:
        raise RuntimeError(f'{source_id}: source error: {source["error"]}')
    if not source['last_success_at']:
        return None

    records = get('/api/v1/source-records', source_id=source_id, since=since.isoformat(), limit=100)['items']
    records = [row for row in records if row['document_id'] and row['published_at']
               and datetime.fromisoformat(row['published_at']) >= since]
    if not records:
        return None
    documents = {row['document_id']: get(f'/api/v1/documents/{row["document_id"]}') for row in records}
    completed = {key: doc for key, doc in documents.items() if doc['status'] in {'done', 'needs_review'}}
    if min_completed is not None and len(completed) < min_completed:
        return None
    if min_completed is None and any(doc['status'] in {'queued', 'processing'} for doc in documents.values()):
        return None

    evidence_count = 0
    events = []
    for doc_id, doc in (completed if min_completed is not None else documents).items():
        if min_completed is None and doc['status'] != 'done':
            raise RuntimeError(f'{doc_id}: {doc["status"]}, {doc["error"]}')
        if doc['processing_meta'].get('provider') != 'openai_compatible' or 'deepseek' not in doc['processing_meta'].get('model', '').lower():
            raise RuntimeError(f'{doc_id}: this document was not processed with DeepSeek')
        page = get('/api/v1/events', source_id=source_id, document_id=doc_id, limit=200)
        if page['total'] > len(page['items']):
            raise RuntimeError(f'{doc_id}: increase the event check coverage')
        for event in page['items']:
            refs = [ref for ref in event['source_records'] if ref['source_id'] == source_id]
            if not refs or not all(urlsplit(ref['source_url']).scheme == 'https' for ref in refs):
                raise RuntimeError(f'{event["id"]}: publisher links are missing')
            if not event['evidence']:
                raise RuntimeError(f'{event["id"]}: event evidence is missing')
            for ev in event['evidence']:
                if doc['text'][ev['start']:ev['end']] != ev['quote']:
                    raise RuntimeError(f'{event["id"]}: an evidence span does not match the saved text')
                evidence_count += 1
            events.append({'id': event['id'], 'type': event['event_type'],
                           'modality': event['modality'], 'subject': event['company_name'],
                           'source_url': refs[0]['source_url']})
    if not events:
        if min_completed is not None and len(completed) < len(documents):
            return None
        raise RuntimeError('Recent documents were processed but contained no events')
    statuses = {status: sum(doc['status'] == status for doc in documents.values())
                for status in sorted({doc['status'] for doc in documents.values()})}
    return {'source': source_id, 'last_poll': source['last_success_at'], 'documents': len(documents),
            'statuses': statuses,
            'events': events, 'evidence_spans': evidence_count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    parser.add_argument('--source', default='corp_msp')
    parser.add_argument('--max-age-days', type=int, default=14)
    parser.add_argument('--wait', type=int, default=180, help='Maximum seconds to wait for a batch')
    parser.add_argument('--min-completed', type=int,
        help='Check available results once this many documents have finished. Report other statuses separately.')
    args = parser.parse_args()
    since = datetime.now(timezone.utc) - timedelta(days=args.max_age_days)
    deadline = time.monotonic() + args.wait
    with httpx.Client(base_url=args.base_url, timeout=20, trust_env=False) as client:
        while True:
            result = check(client, args.source, since, args.min_completed)
            if result:
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return
            if time.monotonic() >= deadline:
                raise SystemExit('No recent completed batch from the automatic source before the deadline')
            time.sleep(3)


if __name__ == '__main__':
    main()
