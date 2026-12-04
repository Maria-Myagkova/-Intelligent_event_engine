"""Validate labels offline or evaluate the configured LLM explicitly with --run-llm."""
import argparse
import json
import math
import statistics
from pathlib import Path
import httpx
from app.documents import content_hash
from app.evaluation import FIELDS, score
from app.extractor import extract
from app.schemas import DocumentExtraction
from app.verification import verify


def from_api(case, base_url):
    document_id = case.get('document_id')
    if not document_id:
        raise ValueError('The case has no document_id from the source export')
    with httpx.Client(base_url=base_url, timeout=20, trust_env=False) as client:
        doc = client.get(f'/api/v1/documents/{document_id}').raise_for_status().json()
        if doc['status'] not in {'done', 'needs_review'}:
            raise ValueError(f"The document is {doc['status']}")
        if content_hash(doc['text']) != content_hash(case['text']):
            raise ValueError('Saved output belongs to a different text revision')
        events = client.get('/api/v1/events', params={'document_id': document_id, 'limit': 200}).raise_for_status().json()
        if events['total'] > len(events['items']):
            raise ValueError('The document has more events than the evaluation fetch can cover')
    records = [{'candidate': event['facts'], 'evidence': event['evidence']} for event in events['items']]
    records.sort(key=lambda record: record['evidence'][0]['start'] if record['evidence'] else -1)
    return records, doc['processing_meta']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('dataset')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run-llm', action='store_true')
    mode.add_argument('--from-api', metavar='BASE_URL', help='Score already processed source documents via the Radar API')
    parser.add_argument('--max-documents', type=int, default=20)
    parser.add_argument('--output', default='data/evaluation/report.json')
    args = parser.parse_args()
    if not 1 <= args.max_documents <= 1000:
        parser.error('max-documents must be 1..1000')
    cases = [json.loads(line) for line in Path(args.dataset).read_text(encoding='utf-8').splitlines() if line.strip()]
    cases = cases[:args.max_documents]
    if not cases:
        parser.error('Dataset is empty')
    hashes = set()
    for case in cases:
        if case.get('gold') is None:
            parser.error(f"Case {case.get('case_id')} has no manual gold. Use {{\"events\": []}} only for an annotated negative case")
        gold = DocumentExtraction.model_validate(case['gold'])
        for candidate in gold.events:
            if errors := verify(candidate, case['text'])[1]:
                parser.error(f"Invalid gold evidence in {case['case_id']}: {', '.join(errors)}")
        digest = content_hash(case['text'])
        if case.get('text_sha256') and case['text_sha256'] != digest:
            parser.error('Text changed after annotation export')
        if digest in hashes:
            parser.error('Duplicate texts would inflate evaluation counts')
        hashes.add(digest)
    if not args.run_llm and not args.from_api:
        print(json.dumps({'validated_cases': len(cases), 'llm_called': False}))
        return
    output = Path(args.output)
    if output.exists():
        parser.error('Report exists; choose a new output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'event_match': 'event_type + normalized subject (annotated aliases only) + modality; repeated keys in source order',
              'cases': [], 'totals': {'tp': 0, 'fp': 0, 'fn': 0},
              'fields': {name: {'correct': 0, 'total': 0} for name in FIELDS}}
    report['skipped'] = []
    for case in cases:
        if args.from_api:
            try:
                records, meta = from_api(case, args.from_api)
            except ValueError as exc:
                report['skipped'].append({'case_id': case['case_id'], 'reason': str(exc)})
                continue
        else:
            records, meta = extract(case['text'])
        predicted = DocumentExtraction.model_validate({'events': [r['candidate'] for r in records]})
        result = score(DocumentExtraction.model_validate(case['gold']), predicted, case.get('subject_aliases'))
        for key in report['totals']:
            report['totals'][key] += result[key]
        for name in FIELDS:
            for key in ['correct', 'total']:
                report['fields'][name][key] += result['fields'][name][key]
        report['cases'].append({'case_id': case['case_id'], 'source_url': case.get('source_url'), 'result': result,
            'records': records, 'meta': meta, 'incomplete': bool(meta['chunk_errors'])})
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'case_id': case['case_id'], **{k: result[k] for k in ['tp', 'fp', 'fn']}}, ensure_ascii=False), flush=True)
    tp, fp, fn = (report['totals'][k] for k in ['tp', 'fp', 'fn'])
    report['precision'] = tp / (tp + fp) if tp + fp else None
    report['recall'] = tp / (tp + fn) if tp + fn else None
    seconds = sorted(c['meta']['elapsed_seconds'] for c in report['cases'])
    report['p50_seconds'] = statistics.median(seconds) if seconds else None
    report['p95_seconds'] = seconds[math.ceil(.95 * len(seconds)) - 1] if seconds else None
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'cases': len(report['cases']), 'skipped': len(report['skipped']),
        'precision': report['precision'], 'recall': report['recall'],
        'p50_seconds': report['p50_seconds'], 'p95_seconds': report['p95_seconds'], 'report': str(output)}))
    if not report['cases']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
