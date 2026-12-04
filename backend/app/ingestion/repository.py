"""Persistence and exact company resolution for data handoff."""
import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ..documents import content_hash, normalize
from ..models import Company, Document, RegistryRelease, SourceRecord
from ..schemas import DocumentInput
from ..verification import valid_inn


@dataclass(frozen=True)
class Incoming:
    external_id: str
    kind: str
    title: str
    text: str
    source_url: str
    fetch_url: str
    mime_type: str
    facts: dict
    raw: dict
    inn: str | None = None
    published_at: datetime | None = None
    source_as_of: date | None = None
    queue_for_llm: bool = False


def digest(value):
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def save_original(root, suffix, data):
    """Archive approved text bytes independently of their normalized representation."""
    folder = Path(root) / 'approved_text'
    folder.mkdir(parents=True, exist_ok=True)
    checksum = hashlib.sha256(data).hexdigest()
    filename = checksum + suffix
    target = folder / filename
    if not target.exists():
        with NamedTemporaryFile(dir=folder, delete=False) as handle:
            handle.write(data)
            temporary = Path(handle.name)
        try:
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return {'original_sha256': checksum, 'original_file': f'approved_text/{filename}'}


def name_key(value):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', value).casefold().replace('ё', 'е')))


def save_record(db, source_id, incoming, initial_snapshot):
    previous = db.scalar(select(SourceRecord).where(
        SourceRecord.source_id == source_id, SourceRecord.external_id == incoming.external_id,
    ).order_by(SourceRecord.revision.desc()).limit(1))
    version = digest([incoming.facts, incoming.text, incoming.source_url, incoming.queue_for_llm])
    if previous and previous.source_version == version:
        return False

    record = SourceRecord(
        source_id=source_id, external_id=incoming.external_id, revision=previous.revision + 1 if previous else 1,
        source_version=version, kind=incoming.kind, inn=incoming.inn, title=incoming.title[:250],
        text=incoming.text, source_url=incoming.source_url, fetch_url=incoming.fetch_url,
        mime_type=incoming.mime_type, published_at=incoming.published_at, source_as_of=incoming.source_as_of,
        initial_snapshot=initial_snapshot, facts=incoming.facts, raw=incoming.raw,
    )
    db.add(record)
    if incoming.queue_for_llm:
        payload = DocumentInput(
            title=record.title, text=normalize(incoming.text), source_id=source_id,
            external_id=incoming.external_id, source_version=version, source_url=incoming.source_url,
            published_at=incoming.published_at,
        )
        fields = payload.model_dump(exclude={'source_url'})
        hashed = content_hash(payload.text)
        statement = insert(Document).values(
            **fields, source_url=str(payload.source_url), content_hash=hashed,
        ).on_conflict_do_nothing(index_elements=[Document.content_hash]).returning(Document.id)
        record.document_id = db.scalar(statement)
        if record.document_id is None:
            record.document_id = db.scalar(select(Document.id).where(Document.content_hash == hashed))
    db.flush()
    return True


def current_registry(db, as_of=None):
    query = select(RegistryRelease)
    if as_of:
        query = query.where(RegistryRelease.as_of <= as_of)
    full = RegistryRelease.files_read == RegistryRelease.files_total
    ordering = (RegistryRelease.as_of.desc(), full.desc(), RegistryRelease.imported_at.desc())
    return db.scalar(query.order_by(*ordering).limit(1))


def resolution(db, inn=None, name=None, region_code=None, ogrn=None, as_of=None):
    release = current_registry(db, as_of)
    if release is None and as_of:
        release = current_registry(db)
    if inn is not None and not valid_inn(inn):
        return {'status': 'unresolved', 'reason': 'invalid_inn', 'company': None}
    if not release:
        return {'status': 'unresolved', 'reason': 'registry_unavailable', 'company': None}
    query = select(Company).where(Company.release_id == release.id)
    if inn is not None:
        query = query.where(Company.inn == inn)
    elif name and region_code:
        query = query.where(Company.name_key == name_key(name), Company.region_code == region_code)
    else:
        return {'status': 'unresolved', 'reason': 'insufficient_identity', 'company': None}
    if ogrn:
        query = query.where(Company.ogrn == ogrn)
    matches = db.scalars(query.order_by(Company.inn).limit(2)).all()
    scope = 'full' if release.files_read == release.files_total else 'sample'
    metadata = {'registry_as_of': release.as_of, 'scope': scope,
                'membership_basis': 'later_snapshot' if as_of and release.as_of > as_of else 'registry_snapshot'}
    if not matches:
        return {**metadata, 'status': 'unresolved',
                'reason': 'not_found_in_' + scope, 'company': None}
    if not inn and (len(matches) > 1 or not ogrn):
        return {**metadata, 'status': 'ambiguous' if len(matches) > 1 else 'unresolved',
                'reason': 'name_match_needs_confirmation', 'company': None,
                'candidates': [{'inn': row.inn, 'name': row.name, 'ogrn': row.ogrn} for row in matches]}
    row = matches[0]
    return {**metadata, 'status': 'resolved', 'reason': 'exact_inn' if inn else 'exact_name_region_ogrn',
            'company': {'inn': row.inn, 'name': row.name, 'ogrn': row.ogrn, 'entity_type': row.entity_type,
                        'region_code': row.region_code, 'okved_main': row.okved_main,
                        'okved_reported': row.okved_reported, 'okved_additional': row.okved_additional,
                        'category': row.category, 'included_on': row.included_on,
                        'source': {'url': release.source_url, 'xml_file': row.xml_file, 'record_id': row.record_id}}}
