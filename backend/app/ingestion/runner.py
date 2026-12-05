"""Schedule independent source polls and persist each result atomically."""
import argparse
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import engine
from ..documents import MAX_BYTES, normalize, parse_file
from ..models import SourceRecord, SourceState, utcnow
from .corpmsp import CORP_MSP, load_corp_msp
from .enrichment import assess_events
from .identity import SME_SEARCH
from .rbc import RBC_RSS, load_rbc
from .income import INCOME, load_income
from .feeds import (
    ERVK, EIS_API, RIA_RSS, VACANCIES_API, Notice, load_contracts, load_ria, load_vacancies, manual_notice, web_url,
)
from .fns import DEBT, FNS, REGISTRY, load_debt, load_registry
from .repository import Incoming, digest, save_original, save_record

log = logging.getLogger('radar.ingestion')
SOURCE_LOCK_BASE = 8052030
SOURCES = {
    'sme_registry': (86400, FNS + REGISTRY + '/'),
    'fns_debt': (86400, FNS + DEBT + '/'),
    'eis': (3600, EIS_API),
    'trudvsem': (3600, VACANCIES_API),
    'ria': (1800, RIA_RSS),
    'corp_msp': (1800, CORP_MSP),
    'ervk': (0, ERVK),
    'entity_enrichment': (180, SME_SEARCH),
    'rbc': (1800, RBC_RSS),
    'fns_income': (86400, FNS + INCOME + '/'),
}


def collect(db, client, source, state, now):
    folder = Path(settings.source_data_dir)
    checkpoint = state.checkpoint
    initial = not checkpoint
    if source == 'sme_registry':
        return load_registry(db, client, folder, settings.source_registry_max_files)
    if source == 'fns_debt':
        return load_debt(db, client, folder, checkpoint, initial)
    if source == 'eis':
        return load_contracts(db, client, settings, checkpoint, initial, now)
    if source == 'trudvsem':
        return load_vacancies(db, client, settings, checkpoint, initial, now)
    if source == 'ria':
        return load_ria(db, client, settings, checkpoint, initial)
    if source == 'corp_msp':
        return load_corp_msp(db, client, settings, checkpoint, initial, now)
    if source == 'entity_enrichment':
        return assess_events(db, client, settings, now)
    if source == 'rbc':
        return load_rbc(db, client, settings, checkpoint, initial, now)
    if source == 'fns_income':
        return load_income(db, client, settings, checkpoint, initial, now)
    raise ValueError(f'Source {source} requires a manual import')


def run_source(source, operation, *, force=False, manual=False):
    interval, _ = SOURCES[source]
    lock_id = SOURCE_LOCK_BASE + tuple(SOURCES).index(source)
    with engine.connect() as connection:
        locked = connection.scalar(text('SELECT pg_try_advisory_lock(:lock_id)'), {'lock_id': lock_id})
        connection.commit()
        if not locked:
            return 'busy'
        try:
            now = utcnow()
            with Session(bind=connection) as db, db.begin():
                state = db.get(SourceState, source)
                if state is None:
                    state = SourceState(source_id=source, checkpoint={}, coverage={}, failures=0)
                    db.add(state)
                if not force and state.next_run_at and state.next_run_at > now:
                    return 'not_due'
                state.last_attempt_at = now
            try:
                with Session(bind=connection) as db, db.begin():
                    state = db.get(SourceState, source)
                    checkpoint, coverage = operation(db, state, now)
                    state.checkpoint, state.coverage = checkpoint, coverage
                    state.last_success_at = utcnow()
                    state.error, state.failures = None, 0
                    delay = 300 if (
                        coverage.get('pages_complete') is False
                        or coverage.get('comparison', '').startswith('waiting')
                        or coverage.get('failed_articles')
                    ) else interval
                    state.next_run_at = None if manual else state.last_success_at + timedelta(seconds=delay)
            except Exception as exc:
                with Session(bind=connection) as db, db.begin():
                    state = db.get(SourceState, source)
                    state.failures += 1
                    state.error = f'{type(exc).__name__}: {exc}'[:800]
                    delay = min(interval, 300 * 2 ** min(state.failures - 1, 8))
                    state.next_run_at = None if manual else utcnow() + timedelta(seconds=delay)
                log.exception('Source %s failed', source)
                return 'error'
            log.info('Source %s backed by PostgreSQL: %s', source, coverage)
            return 'ok'
        finally:
            connection.execute(text('SELECT pg_advisory_unlock(:lock_id)'), {'lock_id': lock_id})
            connection.commit()


def poll(source_ids, *, force, client):
    results = {}
    for source in source_ids:
        try:
            results[source] = run_source(source, lambda db, state, now: collect(db, client, source, state, now), force=force)
        except Exception:
            log.exception('Could not start source %s', source)
            results[source] = 'error'
    return results


def import_notice(path):
    notice = Notice.model_validate_json(Path(path).read_bytes())
    record = manual_notice(notice)

    def store(db, state, now):
        added = save_record(db, 'ervk', record, initial_snapshot=False)
        return state.checkpoint, {'mode': 'manual', 'last_notice': notice.notice_id, 'new_records': int(added)}

    return run_source('ervk', store, force=True, manual=True)


def import_text(source, path, url, external_id):
    valid_source = 'ria.ru' if source == 'ria' else 'zakupki.gov.ru'
    url = web_url(url, valid_source, subdomains=source == 'ria')
    if not url:
        raise ValueError(f'Source URL must use HTTPS on {valid_source}')
    with Path(path).open('rb') as file:
        data = file.read(MAX_BYTES + 1)
    body = normalize(parse_file(Path(path).name, data))
    if len(body) < 20:
        raise ValueError('Document must contain at least 20 text characters')
    if source == 'eis' and not external_id:
        raise ValueError('For EIS, use the procurement record external_id (contract number and supplier INN)')
    key = external_id or url
    if len(key) > 240:
        key = digest(key)
    mime = {
        '.pdf': 'application/pdf', '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.html': 'text/html', '.json': 'application/json', '.xml': 'application/xml',
    }.get(Path(path).suffix.lower(), 'text/plain')
    def store(db, state, now):
        if source == 'eis' and not db.scalar(select(SourceRecord.id).where(
            SourceRecord.source_id == 'eis', SourceRecord.external_id == external_id,
            SourceRecord.kind == 'procurement_contract',
        ).limit(1)):
            raise ValueError('Referenced procurement record does not exist')
        original = save_original(settings.source_data_dir, Path(path).suffix.lower(), data)
        record = Incoming(
            external_id='text:' + key, kind='contract_text' if source == 'eis' else 'news_text',
            title=Path(path).name, text=body, source_url=url, fetch_url=url, mime_type=mime,
            facts={'acquisition': 'approved_file', 'related_external_id': external_id},
            raw={'filename': Path(path).name, **original}, queue_for_llm=True,
        )
        added = save_record(db, source, record, initial_snapshot=False)
        return state.checkpoint, {**state.coverage, 'last_approved_text': record.external_id,
                                  'approved_text_added': added}

    # Serialize with polling but leave the automatic source's health and checkpoint untouched.
    return import_evidence(source, store)


def import_evidence(source, operation):
    lock_id = SOURCE_LOCK_BASE + tuple(SOURCES).index(source)
    with engine.begin() as connection:
        locked = connection.scalar(text('SELECT pg_try_advisory_xact_lock(:lock_id)'), {'lock_id': lock_id})
        if not locked:
            return 'busy'
        with Session(bind=connection) as db:
            state = db.get(SourceState, source) or SourceState(source_id=source, checkpoint={}, coverage={}, failures=0)
            _, coverage = operation(db, state, utcnow())
            state.coverage = coverage
            db.add(state)
            db.flush()
    return 'ok'


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description='Collect public source data')
    commands = parser.add_subparsers(dest='command')
    once = commands.add_parser('once', help='Run one update immediately')
    once.add_argument('sources', nargs='*', metavar='SOURCE')
    notice = commands.add_parser('import-ervk', help='Import one verified public notice')
    notice.add_argument('file')
    content = commands.add_parser('import-text', help='Save an approved file and enqueue it for model extraction')
    content.add_argument('source', choices=['eis', 'ria'])
    content.add_argument('file')
    content.add_argument('--url', required=True)
    content.add_argument('--external-id')
    args = parser.parse_args()
    automatic = [source for source, (interval, _) in SOURCES.items() if interval]
    if args.command == 'import-ervk':
        return int(import_notice(args.file) != 'ok')
    if args.command == 'import-text':
        return int(import_text(args.source, args.file, args.url, args.external_id) != 'ok')
    enabled = list(dict.fromkeys(s.strip() for s in settings.source_enabled.split(',') if s.strip()))
    selected = (args.sources or enabled) if args.command == 'once' else enabled
    if any(source not in automatic for source in selected):
        parser.error(f'Automatic sources: {", ".join(automatic)}')
    if args.command == 'once':
        with public_client() as client:
            return int(any(status != 'ok' for status in poll(selected, force=True, client=client).values()))
    if not selected:
        log.info('No automatic sources selected in SOURCE_ENABLED')
        return 0

    from threading import Event
    stop = Event()

    def schedule(source):
        with public_client() as client:
            while not stop.is_set():
                poll([source], force=False, client=client)
                stop.wait(30)

    with ThreadPoolExecutor(max_workers=len(selected)) as executor:
        tasks = [executor.submit(schedule, source) for source in selected]
        try:
            for task in tasks:
                task.result()
        finally:
            stop.set()


def public_client():
    return httpx.Client(
        follow_redirects=True, timeout=httpx.Timeout(30, connect=10),
        limits=httpx.Limits(max_keepalive_connections=2),
        headers={'User-Agent': 'PSB-Radar/0.1'},
    )


if __name__ == '__main__':
    raise SystemExit(main())
