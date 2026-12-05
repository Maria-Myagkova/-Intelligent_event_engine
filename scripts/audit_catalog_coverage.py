"""Measure source coverage in the current database without requesting model calls."""
import argparse
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from sqlalchemy import func, select, text

from app.db import SessionLocal
from app.ingestion.api import latest_records
from app.ingestion.repository import current_registry
from app.models import Company, DebtRelease, Document, Event, SourceRecord, SourceState


def registry_coverage(db, registry, inns):
    matches = 0
    if registry:
        ordered = sorted(inns)
        for offset in range(0, len(ordered), 1000):
            matches += db.scalar(select(func.count()).select_from(Company).where(
                Company.release_id == registry.id, Company.inn.in_(ordered[offset:offset + 1000])))
    return {'unique_inns': len(inns), 'matched_registry_inns': matches}


def audit(db, cutoff):
    registry = current_registry(db, as_of=cutoff)
    states = {state.source_id: {'last_success_at': state.last_success_at, 'error': state.error, 'coverage': state.coverage}
              for state in db.scalars(select(SourceState))}
    records = {}
    inns = defaultdict(set)
    debt_kind = Counter()
    vacancy_days = Counter()
    eis_links = Counter()
    for record in db.scalars(latest_records().execution_options(yield_per=500)):
        summary = records.setdefault(record.source_id, {
            'records': 0, 'with_inn': 0, 'with_published_at': 0, 'kinds': Counter(), 'with_document': 0,
        })
        summary['records'] += 1
        summary['kinds'][record.kind] += 1
        summary['with_published_at'] += record.published_at is not None
        if record.inn:
            inns[record.source_id].add(record.inn)
            summary['with_inn'] += 1
        summary['with_document'] += record.document_id is not None
        if record.kind == 'tax_debt':
            debt_kind[record.facts.get('observation', 'unknown')] += 1
        if record.kind == 'vacancy_observed' and record.facts.get('created_on'):
            vacancy_days[record.facts['created_on']] += 1
        if record.kind == 'procurement_notice':
            for link in record.facts.get('document_links', []):
                eis_links[link.get('kind') or 'untyped'] += 1
    for source, summary in records.items():
        summary.update(registry_coverage(db, registry, inns[source]))

    current_documents = latest_records().with_only_columns(SourceRecord.document_id).where(
        SourceRecord.document_id.is_not(None))
    document_status = dict(db.execute(select(Document.status, func.count())
                           .where(Document.id.in_(current_documents)).group_by(Document.status)).all())
    event_query = select(Event, Document).join(Document, Document.id == Event.document_id).where(
        Document.id.in_(current_documents))
    events = defaultdict(lambda: {'count': 0, 'with_extracted_inn': 0, 'with_amount': 0, 'modalities': Counter()})
    offsets = events_with_evidence = invalid_offsets = 0
    for event, document in db.execute(event_query.execution_options(yield_per=200)):
        kind = events[event.event_type]
        kind['count'] += 1
        kind['modalities'][event.modality] += 1
        kind['with_extracted_inn'] += event.inn is not None
        kind['with_amount'] += event.facts.get('amount') is not None
        events_with_evidence += bool(event.evidence)
        for evidence in event.evidence:
            offsets += 1
            invalid_offsets += document.text[evidence['start']:evidence['end']] != evidence['quote']
    return {
        'cutoff_for_registry_snapshot': cutoff,
        'registry': {'as_of': registry.as_of, 'companies': registry.companies_read,
                     'files': [registry.files_read, registry.files_total]} if registry else None,
        'debt_releases': [{'as_of': row.as_of, 'published_on': row.published_on, 'rows': row.records_read}
                          for row in db.scalars(select(DebtRelease).order_by(DebtRelease.as_of))],
        'sources': records, 'source_health': states, 'fns_debt_observations': debt_kind,
        'eis_notice_attachment_types': eis_links, 'vacancy_creation_dates': dict(sorted(vacancy_days.items())),
        'automatic_document_status': document_status, 'text_candidates': dict(events),
        'events_with_evidence': events_with_evidence, 'offsets_checked': offsets,
        'offsets_invalid': invalid_offsets,
        'all_event_candidates': db.scalar(select(func.count()).select_from(Event)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--as-of', type=date.fromisoformat, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    with SessionLocal.begin() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
        result = json.dumps(audit(db, args.as_of), ensure_ascii=False, indent=2, default=str) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as output:
            output.write(result)
    else:
        print(result)


if __name__ == '__main__':
    main()
