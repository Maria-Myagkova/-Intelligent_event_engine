"""Check the configured LLM on one local document; no database needed."""
import argparse
import json
from pathlib import Path
from app.documents import parse_file
from app.extractor import extract


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--file', default='examples/contract.txt')
    parser.add_argument('--expect-events', action='store_true')
    args = parser.parse_args()
    source = Path(args.file)
    text = parse_file(source.name, source.read_bytes())
    records, meta = extract(text)
    out = Path('.codex-tmp/llm-smoke.json'); out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({'file': str(source), 'records': records, 'meta': meta}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'provider': meta.get('provider'), 'model': meta.get('model'), 'events': len(records),
        'seconds': meta['elapsed_seconds'], 'input_tokens': meta['input_tokens'], 'output_tokens': meta['output_tokens'],
        'errors': meta['chunk_errors'], 'result': str(out)}, ensure_ascii=False))
    if meta['chunk_errors'] or args.expect_events and not records:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
