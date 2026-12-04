import json
import logging
import time
from pydantic import ValidationError
from .config import settings
from .documents import chunks
from .llm import LLMClient, PROMPT_VERSION, SYSTEM, get_client
from .schemas import Candidate
from .verification import verify

log = logging.getLogger('radar.extraction')


def same_event(first, second):
    a, b = first['candidate'], second['candidate']
    if (a['event_type'], a['subject']['value'].casefold()) != (b['event_type'], b['subject']['value'].casefold()):
        return False
    for field in ('contract_number', 'event_date', 'inn', 'amount'):
        if a[field] and b[field] and a[field]['value'] != b[field]['value']:
            return False
    a_span, b_span = first['evidence'][0], second['evidence'][0]
    return (a_span['start'] == b_span['start']
            or (a_span['start'] < b_span['end'] and b_span['start'] < a_span['end']))


def record_quality(record):
    return len(record['evidence'])


def add_record(records, record, *, prefer_new=False):
    for index, previous in enumerate(records):
        if same_event(previous, record):
            if prefer_new or record_quality(record) > record_quality(previous):
                records[index] = record
            return
    records.append(record)


def omit_unverified_facts(candidate, errors):
    fields = {error.partition(':')[0] for error in errors}
    if fields & {'event_type', 'subject'}:
        return None, []
    update = {field: None for field in fields if field in type(candidate).model_fields}
    if 'currency' in update:
        update['amount'] = None
    if any(detail.kind in fields for detail in candidate.details):
        update['details'] = [detail for detail in candidate.details if detail.kind not in fields]
    return candidate.model_copy(update=update), sorted(fields)


def validate_answer(raw, chunk, offset):
    reply = json.loads(raw)
    if (not isinstance(reply, dict) or set(reply) != {'events'}
            or not isinstance(reply['events'], list) or len(reply['events']) > 12):
        raise ValueError('JSON должен содержать только массив events (до 12 записей)')
    checked, schema_errors = [], []
    for index, item in enumerate(reply['events']):
        try:
            candidate = Candidate.model_validate(item)
        except ValidationError as exc:
            schema_errors.append(f'events[{index}]: {exc.errors(include_input=False, include_context=False)}')
            continue
        checked.append((candidate, *verify(candidate, chunk, offset)))
    named_claims = {(c.event_type, c.modality, c.event_quote) for c, _, errors in checked if not errors}
    checked = [(c, evidence, errors) for c, evidence, errors in checked
               if not (errors == ['subject: нужно конкретное название субъекта из текста']
                       and (c.event_type, c.modality, c.event_quote) in named_claims)]
    return checked, schema_errors


def extract(text: str, client: LLMClient | None = None, heartbeat=None):
    client = client or get_client()
    records, chunk_errors, calls, field_warnings = [], [], [], []
    started = time.monotonic()
    runtime = client.metadata() if hasattr(client, 'metadata') else {'provider': 'test'}
    parts = list(chunks(text, settings.chunk_chars, settings.chunk_overlap))
    for index, (offset, chunk) in enumerate(parts):
        if heartbeat:
            heartbeat(index, len(parts))
        correction = None
        valid_records = []
        for attempt in range(2):
            try:
                call_started = time.monotonic()
                raw, meta = client.chat(chunk, correction)
                calls.append({'chunk': index, 'attempt': attempt + 1,
                              'seconds': round(time.monotonic() - call_started, 2), **meta})
                checked, schema_errors = validate_answer(raw, chunk, offset)
                errors = schema_errors + [e for _, _, errors in checked for e in errors]
                if errors:
                    calls[-1]['validation_error'] = '; '.join(errors)[:1800]
                for candidate, evidence, candidate_errors in checked:
                    if not candidate_errors:
                        add_record(valid_records, {'candidate': candidate.model_dump(mode='json'), 'evidence': evidence},
                                   prefer_new=attempt == 1)
                    elif attempt == 1:
                        cleaned, fields = omit_unverified_facts(candidate, candidate_errors)
                        if cleaned is not None:
                            clean_evidence, remaining = verify(cleaned, chunk, offset)
                            if not remaining:
                                add_record(valid_records, {'candidate': cleaned.model_dump(mode='json'),
                                                           'evidence': clean_evidence})
                                field_warnings.append({'chunk': index, 'fields': fields, 'errors': candidate_errors})
                                continue
                        chunk_errors.append({'chunk': index, 'offset': offset, 'error': '; '.join(candidate_errors)[:1800]})
                if errors and attempt == 0:
                    raise ValueError('; '.join(errors))
                if schema_errors and attempt == 1:
                    chunk_errors.append({'chunk': index, 'offset': offset, 'error': '; '.join(schema_errors)[:1800]})
                break
            except ValueError as exc:
                correction = str(exc)[:1800]
                log.warning('Chunk %d attempt %d failed validation', index + 1, attempt + 1)
                if attempt == 1:
                    chunk_errors.append({'chunk': index, 'offset': offset, 'error': correction})
        for record in valid_records:
            add_record(records, record)
    records.sort(key=lambda record: record['evidence'][0]['start'])
    return records, {**runtime, 'prompt_version': PROMPT_VERSION, 'chunks_total': len(parts),
                     'elapsed_seconds': round(time.monotonic() - started, 2),
                     'input_tokens': sum(c.get('input_tokens') or 0 for c in calls),
                     'output_tokens': sum(c.get('output_tokens') or 0 for c in calls),
                     'calls': calls, 'chunk_errors': chunk_errors, 'field_warnings': field_warnings}
