"""Run real extraction without requiring PostgreSQL. PYTHONPATH=backend."""
import json
from pathlib import Path
from app.documents import normalize
from app.extractor import extract

path = Path('examples/contract.txt')
records, meta = extract(normalize(path.read_text(encoding='utf-8')))
result = {'input': str(path), 'synthetic': True, 'records': records, 'meta': meta}
output = Path('.codex-tmp/ollama-smoke.json')
output.parent.mkdir(exist_ok=True)
output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'events': len(records), 'seconds': meta['elapsed_seconds'], 'errors': meta['chunk_errors'], 'result': str(output)}, ensure_ascii=False))
if not records or meta['chunk_errors']:
    raise SystemExit(1)
