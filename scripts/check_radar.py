"""Check the real automatic source feed, identity boundaries and quote anchors."""
import argparse
import json
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Document, SourceRecord


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with httpx.Client(base_url=args.base_url, timeout=30, trust_env=False) as client:
        def get(path, **params):
            return client.get(path, params=params).raise_for_status().json()
        report = {'lanes': {}, 'events_checked': 0, 'spans_checked': 0, 'cases': [], 'errors': []}
        seen = set()
        for lane in ('ready', 'review', 'market'):
            page = get('/api/v1/radar/events', lane=lane, limit=50)
            report['lanes'][lane] = page['total']
            items = page['items']
            for offset in range(50, page['total'], 50):
                items += get('/api/v1/radar/events', lane=lane, limit=50, offset=offset)['items']
            for summary in items:
                card = get('/api/v1/radar/events/' + summary['id'])
                assert card['lane'] == lane and card['id'] not in seen
                seen.add(card['id'])
                if lane == 'ready':
                    assert card['inn'] and card['identity']['status'] == 'verified', card['id']
                if lane == 'market':
                    assert card['event_type'] in {'support_program', 'industry_change'}, card['id']
                    assert not card['inn'], card['id']
                if lane == 'review':
                    assert card['review_reasons'], card['id']
                if card.get('document_id'):
                    document = get('/api/v1/documents/' + card['document_id'])
                    for proof in card['evidence']:
                        assert document['text'][proof['start']:proof['end']] == proof['quote'], card['id']
                        report['spans_checked'] += 1
                assert card['source']['url'], card['id']
                report['events_checked'] += 1
                report['cases'].append({'id': card['id'], 'type': card['event_type'], 'subject': card['subject'],
                    'lane': lane, 'inn': card['inn'], 'reasons': card['review_reasons'],
                    'url': card['source']['url']})
        with SessionLocal() as db:
            current_docs = select(SourceRecord.document_id).where(SourceRecord.source_id.in_(['rbc', 'corp_msp']))
            statuses = dict(db.execute(select(Document.status, func.count()).where(Document.id.in_(current_docs))
                                      .group_by(Document.status)).all())
            report['automatic_documents'] = statuses
            scenarios = (
                ('unnamed_operator', '%производство препаратов%', 'review', 'business_expansion'),
                ('non_business', '%холодильный склад в Киеве%', None, None),
                ('market_indicator', '%Турпоток из России%', 'market', 'industry_change'),
            )
            for name, title, expected_lane, expected_type in scenarios:
                document = db.scalar(select(Document).where(Document.source_id == 'rbc', Document.title.ilike(title))
                                     .order_by(Document.observed_at.desc()).limit(1))
                result = {'scenario': name, 'status': document.status if document else 'not_collected'}
                if document and document.status == 'done':
                    expected_events = get('/api/v1/events', document_id=document.id, limit=200)['items']
                    if expected_type:
                        matches = [item for item in expected_events if item['event_type'] == expected_type]
                        result['passed'] = bool(matches) and all(
                            get('/api/v1/radar/events/text:' + item['id'])['lane'] == expected_lane for item in matches)
                    else:
                        result['passed'] = not expected_events
                report.setdefault('scenarios', []).append(result)
        report['scenarios_complete'] = all(case.get('passed') is True for case in report['scenarios'])
        report['pending_scenarios'] = [case['scenario'] for case in report['scenarios'] if 'passed' not in case]
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
        print(json.dumps({key: value for key, value in report.items() if key != 'cases'}, ensure_ascii=False))
        if any(case.get('passed') is False for case in report['scenarios']):
            raise SystemExit(1)


if __name__ == '__main__':
    main()
