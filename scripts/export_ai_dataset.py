"""Export source evidence for manual annotation. gold=null never means 'no events'."""
import argparse
import json
from collections import Counter
from pathlib import Path
from sqlalchemy import or_, select
from app.db import SessionLocal
from app.documents import content_hash, normalize
from app.models import SourceRecord, Document


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='data/evaluation/unlabelled.jsonl')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--source-id')
    parser.add_argument('--include-structured', action='store_true',
        help='Also export structured summaries; not original contract/article texts')
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.error('limit must be 1..1000')
    output = Path(args.output)
    if output.exists():
        parser.error('Output exists; choose a new path to preserve manual labels')
    with SessionLocal() as db:
        newer = SourceRecord.__table__.alias('newer')
        query = select(SourceRecord).where(~select(newer.c.id).where(
            newer.c.source_id == SourceRecord.source_id, newer.c.external_id == SourceRecord.external_id,
            newer.c.revision > SourceRecord.revision).exists())
        eligible = SourceRecord.document_id.is_not(None)
        if args.include_structured:
            eligible = or_(eligible, SourceRecord.kind.in_(['procurement_notice', 'procurement_contract',
                'vacancy_observed', 'tax_debt', 'business_activity_notice']))
        query = query.where(eligible)
        if args.source_id:
            query = query.where(SourceRecord.source_id == args.source_id)
        rows = db.scalars(query.order_by(SourceRecord.observed_at.desc(), SourceRecord.id).limit(args.limit)).all()
        result = []
        for r in rows:
            document = db.get(Document, r.document_id) if r.document_id else None
            body = document.text if document else normalize(r.text)
            result.append({'case_id': r.id, 'document_id': r.document_id, 'source_id': r.source_id,
            'source_url': r.source_url, 'source_kind': r.kind, 'external_id': r.external_id,
            'source_version': r.source_version, 'initial_snapshot': r.initial_snapshot,
            'evaluation_unit': 'queued_text' if r.document_id else 'structured_summary',
            'text_sha256': content_hash(body), 'text': body, 'gold': None})
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in result), encoding='utf-8')
    print(json.dumps({'exported': len(result), 'kinds': dict(Counter(r['source_kind'] for r in result)),
        'output': str(output), 'labelled': 0, 'note': 'gold=null requires manual labels; no model called'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
