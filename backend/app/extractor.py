import logging
import time
from pydantic import ValidationError
from .config import settings
from .documents import chunks
from .llm import LLMClient, OllamaClient, PROMPT_VERSION, SYSTEM, get_client
from .schemas import Extraction
from .verification import verify

log = logging.getLogger('radar.extraction')


def extract(text: str, client: LLMClient | None = None, heartbeat=None):
    client = client or get_client()
    records, chunk_errors, calls, seen = [], [], [], set()
    started = time.monotonic()
    runtime = client.metadata() if hasattr(client, 'metadata') else {'provider': 'test'}
    parts = list(chunks(text, settings.chunk_chars, settings.chunk_overlap))
    for index, (offset, chunk) in enumerate(parts):
        if heartbeat:
            heartbeat(index, len(parts))
        correction = None
        for attempt in range(2):
            try:
                call_started = time.monotonic()
                raw, meta = client.chat(chunk, correction)
                calls.append({'chunk': index, 'attempt': attempt + 1,
                              'seconds': round(time.monotonic() - call_started, 2), **meta})
                parsed = Extraction.model_validate_json(raw)
                checked = [(c, *verify(c, chunk, offset)) for c in parsed.events]
                errors = [e for _, _, errors in checked for e in errors]
                if errors:
                    raise ValueError('; '.join(errors))
                for candidate, evidence, _ in checked:
                    key = (candidate.event_type, candidate.subject.value, candidate.subject_role,
                           evidence[0]['start'], candidate.contract_number.value if candidate.contract_number else None)
                    if key not in seen:
                        seen.add(key)
                        records.append({'candidate': candidate.model_dump(mode='json'), 'evidence': evidence})
                break
            except (ValidationError, ValueError) as exc:
                correction = ('JSON не соответствует схеме: ' + str(exc.errors(include_input=False))[:1800]
                              if isinstance(exc, ValidationError) else str(exc)[:1800])
                log.warning('Chunk %d attempt %d failed validation', index + 1, attempt + 1)
                if attempt == 1:
                    chunk_errors.append({'chunk': index, 'offset': offset, 'error': correction})
    return records, {**runtime, 'prompt_version': PROMPT_VERSION, 'chunks_total': len(parts),
                     'elapsed_seconds': round(time.monotonic() - started, 2),
                     'input_tokens': sum(c.get('input_tokens') or 0 for c in calls),
                     'output_tokens': sum(c.get('output_tokens') or 0 for c in calls),
                     'calls': calls, 'chunk_errors': chunk_errors}
