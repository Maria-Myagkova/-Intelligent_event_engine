"""Validate labels offline or evaluate the configured LLM explicitly with --run-llm."""
import argparse
import json
import math
import statistics
from pathlib import Path
from app.documents import content_hash
from app.evaluation import FIELDS, score
from app.extractor import extract
from app.schemas import Extraction


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('dataset')
    parser.add_argument('--run-llm', action='store_true')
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
        Extraction.model_validate(case['gold'])
        digest = content_hash(case['text'])
        if case.get('text_sha256') and case['text_sha256'] != digest:
            parser.error('Text changed after annotation export')
        if digest in hashes:
            parser.error('Duplicate texts would inflate evaluation counts')
        hashes.add(digest)
    if not args.run_llm:
        print(json.dumps({'validated_cases': len(cases), 'llm_called': False}))
        return
    output = Path(args.output)
    if output.exists():
        parser.error('Report exists; choose a new output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'event_match': 'exact event_type + subject.value + modality; repeated keys paired in source order',
              'cases': [], 'totals': {'tp': 0, 'fp': 0, 'fn': 0},
              'fields': {name: {'correct': 0, 'total': 0} for name in FIELDS}}
    for case in cases:
        records, meta = extract(case['text'])
        predicted = Extraction.model_validate({'events': [r['candidate'] for r in records]})
        result = score(Extraction.model_validate(case['gold']), predicted)
        for key in report['totals']:
            report['totals'][key] += result[key]
        for name in FIELDS:
            for key in ['correct', 'total']:
                report['fields'][name][key] += result['fields'][name][key]
        report['cases'].append({'case_id': case['case_id'], 'result': result,
            'records': records, 'meta': meta, 'incomplete': bool(meta['chunk_errors'])})
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'case_id': case['case_id'], **{k: result[k] for k in ['tp', 'fp', 'fn']}}, ensure_ascii=False), flush=True)
    tp, fp, fn = (report['totals'][k] for k in ['tp', 'fp', 'fn'])
    report['precision'] = tp / (tp + fp) if tp + fp else None
    report['recall'] = tp / (tp + fn) if tp + fn else None
    seconds = sorted(c['meta']['elapsed_seconds'] for c in report['cases'])
    report['p50_seconds'] = statistics.median(seconds)
    report['p95_seconds'] = seconds[math.ceil(.95 * len(seconds)) - 1]
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'cases': len(cases), 'precision': report['precision'], 'recall': report['recall'],
        'p50_seconds': report['p50_seconds'], 'p95_seconds': report['p95_seconds'], 'report': str(output)}))


if __name__ == '__main__':
    main()
