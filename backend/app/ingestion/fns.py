"""Discover official FNS releases and import archived XML into PostgreSQL."""
import hashlib
import io
import re
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from itertools import chain
import os
from urllib.parse import urljoin, urlsplit
from zipfile import ZipFile

import httpx

from defusedxml.ElementTree import fromstring, iterparse
from psycopg.types.json import Json
from sqlalchemy import and_, select
from sqlalchemy.orm import aliased
from sqlalchemy.dialects.postgresql import insert

from ..models import Company, DebtBalance, DebtRelease, RegistryRelease, SourceRecord, uid
from ..verification import valid_inn
from .repository import current_registry, digest, name_key

MOSCOW = timezone(timedelta(hours=3), 'MSK')
REGISTRY = '7707329152-rsmp'
DEBT = '7707329152-debtam'
FNS = 'https://www.nalog.gov.ru/opendata/'
MAX_ARCHIVE_BYTES = 5 * 1024**3
MAX_XML_BYTES = 32 * 1024**2
MAX_EXPANDED_BYTES = 60 * 1024**3
CATEGORIES = {'1': 'micro', '2': 'small', '3': 'medium'}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a' and (url := dict(attrs).get('href')):
            self.urls.append(url)


def passport(client, dataset):
    url = FNS + dataset + '/'
    response = client.get(url)
    response.raise_for_status()
    parser = Links()
    parser.feed(response.text)
    releases, schemas = {}, {}
    path = f'/opendata/{dataset}/'
    for link in parser.urls:
        target = urlsplit(urljoin(str(response.url), link))
        if target.scheme != 'https' or target.netloc not in {'file.nalog.ru', 'data.nalog.ru'}:
            continue
        if not target.path.startswith(path):
            continue
        name = target.path.removeprefix(path)
        if match := re.fullmatch(r'data-(\d{8})-structure-(\d{8})\.zip', name):
            day = datetime.strptime(match[1], '%d%m%Y' if dataset == REGISTRY else '%Y%m%d').date()
            releases[day] = (target.geturl(), match[2])
        elif match := re.fullmatch(r'structure-(\d{8})\.xsd', name):
            schemas[match[1]] = target.geturl()
    if not releases:
        raise ValueError(f'No ZIP releases found in FNS passport {dataset}')
    selected = sorted(releases.items(), reverse=True)[:1 if dataset == REGISTRY else 2]
    result = []
    for day, (archive, schema_version) in selected:
        schema = schemas.get(schema_version)
        if schema is None:
            raise ValueError(f'No XSD {schema_version} for {day} in FNS passport')
        result.append((day, archive, schema))
    return result


def read_day(value):
    return datetime.strptime(value, '%d.%m.%Y').date()


def identity(response):
    return response.headers.get('x-amz-meta-sha256') or response.headers.get('etag') or response.headers.get('last-modified')


def release_fingerprint(client, url, schema, selection):
    response = client.head(url)
    response.raise_for_status()
    return digest([url, schema, identity(response), selection])


class RemoteZip(io.RawIOBase):
    """Bounded HTTP-range reader for explicitly limited registry demonstrations."""
    BLOCK_SIZE = 1024 * 1024

    def __init__(self, client, url):
        self.client, self.url, self.position = client, url, 0
        with client.stream('GET', url, headers={'Range': 'bytes=0-0', 'Accept-Encoding': 'identity'}) as response:
            match = re.fullmatch(r'bytes 0-0/(\d+)', response.headers.get('content-range', ''))
            if response.status_code != 206 or not match:
                raise ValueError('FNS server requires a full download for this archive')
            self.size = int(match[1])
            self.etag = response.headers.get('etag')
        if not 0 < self.size <= MAX_ARCHIVE_BYTES:
            raise ValueError('FNS ZIP size exceeds configured bounds')
        self.block = lru_cache(maxsize=4)(self._block)

    def _block(self, start):
        end = min(start + self.BLOCK_SIZE, self.size) - 1
        headers = {'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity'}
        if self.etag:
            headers['If-Range'] = self.etag
        with self.client.stream('GET', self.url, headers=headers) as response:
            if response.status_code != 206 or response.headers.get('content-range') != f'bytes {start}-{end}/{self.size}':
                raise ValueError('FNS returned an unexpected ZIP range')
            if self.etag and response.headers.get('etag') != self.etag:
                raise ValueError('FNS ZIP changed during range download')
            block = response.read()
        if len(block) != end - start + 1:
            raise ValueError('Incomplete ZIP range')
        return block

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.size)[whence] + offset
        if self.position < 0:
            raise OSError('Negative file offset')
        return self.position

    def read(self, size=-1):
        remaining = max(0, self.size - self.position) if size < 0 else max(0, min(size, self.size - self.position))
        blocks = []
        while remaining:
            start = self.position // self.BLOCK_SIZE * self.BLOCK_SIZE
            offset = self.position - start
            block = self.block(start)[offset:offset + remaining]
            blocks.append(block)
            self.position += len(block)
            remaining -= len(block)
        return b''.join(blocks)

    def close(self):
        if hasattr(self, 'block'):
            self.block.cache_clear()
        super().close()


def download_archive(client, url, folder):
    folder.mkdir(parents=True, exist_ok=True)
    metadata = client.head(url)
    metadata.raise_for_status()
    expected_hash = metadata.headers.get('x-amz-meta-sha256')
    token = digest([url, identity(metadata)])
    filename = Path(urlsplit(url).path).name
    target = folder / f'{token}-{filename}'
    if target.exists():
        return target
    partial = target.with_suffix('.part')
    size = int(metadata.headers.get('content-length', '0'))
    # Some FNS origins omit Accept-Ranges from HEAD, so probe a single byte before downloading.
    with client.stream('GET', url, headers={'Range': 'bytes=0-0', 'Accept-Encoding': 'identity'}) as probe:
        bounds = re.fullmatch(r'bytes 0-0/(\d+)', probe.headers.get('content-range', ''))
        range_supported = probe.status_code == 206 and bounds is not None
        if range_supported:
            size = int(bounds[1])
    if size > MAX_ARCHIVE_BYTES:
        raise ValueError('FNS ZIP exceeds configured bounds')
    if range_supported:
        size_per_request = 8 * 1024**2
        etag = metadata.headers.get('etag')
        with partial.open('ab') as handle:
            start = handle.tell()
            if start > size:
                raise ValueError('FNS partial archive is longer than its source')
            while start < size:
                end = min(start + size_per_request, size) - 1
                headers = {'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity'}
                if etag:
                    headers['If-Range'] = etag
                for attempt in range(3):
                    try:
                        with client.stream('GET', url, headers=headers) as response:
                            if response.status_code != 206 or response.headers.get('content-range') != f'bytes {start}-{end}/{size}':
                                raise ValueError('FNS returned an unexpected download range')
                            if etag and response.headers.get('etag') != etag:
                                raise ValueError('FNS ZIP changed during the download')
                            chunk = response.read()
                        break
                    except httpx.TransportError:
                        if attempt == 2:
                            raise
                if len(chunk) != end - start + 1:
                    raise ValueError('Incomplete FNS download range')
                handle.write(chunk)
                start += len(chunk)
    else:
        with partial.open('wb') as handle, client.stream('GET', url, headers={'Accept-Encoding': 'identity'}) as response:
            response.raise_for_status()
            expected_hash = response.headers.get('x-amz-meta-sha256') or expected_hash
            for chunk in response.iter_bytes(1024 * 1024):
                if handle.tell() + len(chunk) > MAX_ARCHIVE_BYTES:
                    raise ValueError('FNS ZIP exceeds configured bounds')
                handle.write(chunk)
    with partial.open('rb') as handle:
        if expected_hash is not None and hashlib.file_digest(handle, 'sha256').hexdigest() != expected_hash.lower():
            partial.unlink()
            raise ValueError('FNS archive SHA-256 mismatch')
    with ZipFile(partial):
        pass
    os.replace(partial, target)
    return target


@contextmanager
def archive_file(client, url, archive_dir, sample=False):
    if sample:
        with RemoteZip(client, url) as remote, ZipFile(remote) as archive:
            yield archive
    else:
        with ZipFile(download_archive(client, url, archive_dir)) as archive:
            yield archive


def schema_check(client, url, fields):
    response = client.get(url)
    response.raise_for_status()
    tree = fromstring(response.content, forbid_dtd=True)
    names = {node.get('name') for node in tree.iter()}
    if not fields.issubset(names):
        raise ValueError('FNS XSD no longer defines all required fields')


def members(archive):
    files = [entry for entry in archive.infolist() if not entry.is_dir() and entry.filename.lower().endswith('.xml')]
    if not files or len(files) > 25_000 or any(entry.file_size > MAX_XML_BYTES for entry in files):
        raise ValueError('Unexpected FNS ZIP directory')
    if sum(entry.file_size for entry in files) > MAX_EXPANDED_BYTES:
        raise ValueError('Uncompressed FNS archive exceeds configured bounds')
    if len(files) != len({entry.filename for entry in files}):
        raise ValueError('Duplicate file name in FNS ZIP')
    return files


def records(archive, files):
    for entry in files:
        with archive.open(entry) as stream:
            parser = iterparse(stream, events=('start', 'end'), forbid_dtd=True)
            _, root = next(parser)
            if root.tag != 'Файл':
                raise ValueError(f'Unexpected XML root in {entry.filename}')
            expected = int(root.attrib['КолДок'])
            count = 0
            for event, node in parser:
                if event == 'end' and node.tag == 'Документ':
                    yield entry.filename, node
                    count += 1
                    root.remove(node)
            if count != expected:
                raise ValueError(f'FNS document count mismatch in {entry.filename}')


def registry_row(filename, node, release_day):
    if read_day(node.attrib['ДатаСост']) != release_day:
        raise ValueError('FNS registry file has mixed snapshot dates')
    company = node.find('ОргВклМСП')
    entity_type = 'legal_entity'
    if company is not None:
        inn, ogrn = company.attrib['ИННЮЛ'], company.attrib['ОГРН']
        name = company.get('НаимОргСокр') or company.attrib['НаимОрг']
    else:
        company = node.find('ИПВклМСП')
        entity_type = 'individual_entrepreneur'
        inn, ogrn = company.attrib['ИННФЛ'], company.attrib['ОГРНИП']
        person = company.find('ФИОИП')
        if person is None:
            person = company.find('ФИО')
        if person is None:
            raise ValueError('FNS registry entrepreneur has no name')
        name = 'ИП ' + ' '.join(person.attrib[field] for field in ('Фамилия', 'Имя', 'Отчество') if person.get(field))
    if not valid_inn(inn) or not re.fullmatch(r'[0-9]{13}(?:[0-9]{2})?', ogrn):
        raise ValueError(f'FNS registry record has invalid identity in {filename}')
    location = node.find('СведМН')
    if location is None:
        location = company.find('СведМН')
    declared = node.find('СвОКВЭД')
    reported = node.find('СвОКВЭДотч')
    main = declared.find('СвОКВЭДОсн') if declared is not None else None
    reported_main = next((child for child in reported if 'Осн' in child.tag), None) if reported is not None else None
    additional = [] if declared is None else [
        row.get('КодОКВЭД') for row in declared.findall('СвОКВЭДДоп') if row.get('КодОКВЭД')]
    return (
        inn, name, name_key(name), ogrn, entity_type, location.get('КодРегион') if location is not None else None,
        main.get('КодОКВЭД') if main is not None else None,
        reported_main.get('КодОКВЭД') if reported_main is not None else None,
        Json(additional), CATEGORIES[node.attrib['КатСубМСП']], read_day(node.attrib['ДатаВклМСП']),
        filename, node.attrib['ИдДок'],
    )


def copy_rows(db, table, columns, rows):
    count = 0
    driver = db.connection().connection.driver_connection
    with driver.cursor() as cursor, cursor.copy(f'COPY {table} ({columns}) FROM STDIN') as copy:
        for row in rows:
            copy.write_row(row)
            count += 1
    return count


def load_registry(db, client, folder, max_files):
    (day, url, schema), = passport(client, REGISTRY)
    fingerprint = release_fingerprint(client, url, schema, max_files)
    release = db.scalar(select(RegistryRelease).where(RegistryRelease.fingerprint == fingerprint))
    if release is None:
        schema_check(client, schema, {'Документ', 'ИННЮЛ', 'ИННФЛ', 'КатСубМСП', 'ДатаСост'})
        release_id = uid()
        with archive_file(client, url, folder, sample=bool(max_files)) as archive:
            files = members(archive)
            selected = files[:max_files] if max_files else files
            release = RegistryRelease(id=release_id, as_of=day, source_url=url, schema_url=schema,
                                      fingerprint=fingerprint, files_read=len(selected), files_total=len(files), companies_read=0)
            db.add(release)
            db.flush()
            release.companies_read = copy_rows(
                db, 'registry_companies',
                'release_id, inn, name, name_key, ogrn, entity_type, region_code, okved_main, okved_reported, '
                'okved_additional, category, included_on, xml_file, record_id',
                ((release_id, *registry_row(filename, node, day)) for filename, node in records(archive, selected)),
            )
            if release.companies_read == 0:
                raise ValueError('FNS registry release has no companies')
        db.flush()
    active = current_registry(db)
    return {'release': active.fingerprint}, {
        'scope': 'full' if active.files_read == active.files_total else 'sample',
        'as_of': active.as_of.isoformat(), 'companies': active.companies_read, 'files_read': active.files_read,
        'files_total': active.files_total, 'source_url': active.source_url, 'schema_url': active.schema_url,
    }


def kopecks(value):
    amount = Decimal(value) * 100
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError('Unexpected FNS monetary precision')
    return int(amount)


def debt_row(filename, node, publication, snapshot):
    state = read_day(node.attrib['ДатаСост'])
    if read_day(node.attrib['ДатаДок']) != publication or state != snapshot:
        raise ValueError('Inconsistent dates within FNS debt release')
    taxpayer = node.find('СведНП')
    inn = taxpayer.attrib['ИННЮЛ']
    if len(inn) != 10 or not valid_inn(inn):
        raise ValueError(f'FNS debt record has invalid INN in {filename}')
    taxes = node.findall('СведНедоим')
    if not taxes:
        raise ValueError(f'FNS debt record has no balances in {filename}')
    total = 0
    for tax in taxes:
        amount = kopecks(tax.attrib['ОбщСумНедоим'])
        if amount != sum(kopecks(tax.attrib[field]) for field in ('СумНедНалог', 'СумПени', 'СумШтраф')):
            raise ValueError(f'FNS debt components do not sum to row total in {filename}')
        total += amount
    return inn, taxpayer.attrib['НаимОрг'], total, filename, node.attrib['ИдДок']


def load_debt_release(db, client, folder, day, url, schema):
    fingerprint = release_fingerprint(client, url, schema, 'full')
    existing = db.scalar(select(DebtRelease).where(DebtRelease.fingerprint == fingerprint))
    if existing is not None:
        return existing
    schema_check(client, schema, {'Документ', 'ИННЮЛ', 'ДатаСост', 'ОбщСумНедоим'})
    with archive_file(client, url, folder) as archive:
        iterator = records(archive, members(archive))
        first = next(iterator, None)
        if first is None:
            raise ValueError('FNS debt release has no records')
        snapshot = read_day(first[1].attrib['ДатаСост'])
        if snapshot > day:
            raise ValueError('FNS debt snapshot is later than its publication')
        item = DebtRelease(
            id=uid(), as_of=snapshot, published_on=day, source_url=url, schema_url=schema,
            fingerprint=fingerprint, records_read=0,
        )
        db.add(item)
        db.flush()
        item.records_read = copy_rows(
            db, 'debt_balances', 'release_id, inn, company_name, total_kopecks, xml_file, record_id',
            ((item.id, *debt_row(filename, node, day, snapshot)) for filename, node in chain([first], iterator)),
        )
    db.flush()
    return item


def debt_evidence(release, row):
    return {
        'url': release.source_url, 'xml_file': row.xml_file, 'record_id': row.record_id,
        'source_as_of': release.as_of.isoformat(), 'published_on': release.published_on.isoformat(),
        'paths': {'inn': 'Документ/СведНП/@ИННЮЛ', 'total': 'sum(Документ/СведНедоим/@ОбщСумНедоим)'},
    }


def compare_debt(db, old, new, registry, initial_snapshot):
    previous = aliased(DebtBalance)
    query = select(DebtBalance, previous).join(
        Company, and_(Company.release_id == registry.id, Company.inn == DebtBalance.inn),
    ).outerjoin(previous, and_(previous.release_id == old.id, previous.inn == DebtBalance.inn)).where(
        DebtBalance.release_id == new.id,
        (previous.inn.is_(None)) | (DebtBalance.total_kopecks > previous.total_kopecks),
    )
    count = 0
    # Bounded batches keep the importer independent of the total archive size.
    last_inn = ''
    while rows := db.execute(query.where(DebtBalance.inn > last_inn).order_by(DebtBalance.inn).limit(1000)).all():
        identifiers = [f'{new.as_of}:{old.as_of}:{current.inn}' for current, _ in rows]
        existing = dict()
        prior_records = db.scalars(select(SourceRecord).where(
            SourceRecord.source_id == 'fns_debt', SourceRecord.external_id.in_(identifiers),
        ).distinct(SourceRecord.external_id).order_by(SourceRecord.external_id, SourceRecord.revision.desc()))
        for record in prior_records:
            existing[record.external_id] = (record.revision, record.source_version)
        batch = []
        for (current, prior), external_id in zip(rows, identifiers):
            change = current.total_kopecks - prior.total_kopecks if prior else None
            facts = {
                'observation': 'increased' if prior else 'appeared_in_release',
                'currency': 'RUB', 'current_total_kopecks': current.total_kopecks,
                'previous_total_kopecks': prior.total_kopecks if prior else None, 'change_kopecks': change,
                'current': debt_evidence(new, current), 'previous': debt_evidence(old, prior) if prior else None,
            }
            title = f'Раскрытая задолженность ФНС, ИНН {current.inn}'
            amount = f'{Decimal(current.total_kopecks) / 100:.2f} ₽'
            description = f'{title}. На {new.as_of:%d.%m.%Y} в выпуске ФНС указана сумма {amount}.'
            if change is not None:
                description += f' Рост с {old.as_of:%d.%m.%Y} составил {Decimal(change) / 100:.2f} ₽.'
            else:
                description += f' В выпуске на {old.as_of:%d.%m.%Y} запись отсутствует.'
            version = digest(facts)
            revision, prior_version = existing.get(external_id, (0, None))
            if version == prior_version:
                continue
            batch.append(dict(
                id=uid(), source_id='fns_debt',
                external_id=external_id,
                revision=revision + 1, source_version=version, kind='tax_debt', inn=current.inn, title=title,
                text=description, source_url=new.source_url, fetch_url=new.source_url, mime_type='application/xml',
                published_at=datetime.combine(new.published_on, time(), tzinfo=MOSCOW), source_as_of=new.as_of,
                initial_snapshot=initial_snapshot, facts=facts,
                raw={'current': facts['current'], 'previous': facts['previous']},
            ))
        if batch:
            statement = insert(SourceRecord).values(batch)
            db.execute(statement)
            count += len(batch)
        last_inn = rows[-1][0].inn
    return count


def load_debt(db, client, folder, checkpoint, initial_snapshot):
    releases = [load_debt_release(db, client, folder, *item) for item in reversed(passport(client, DEBT))]
    registry = current_registry(db)
    coverage = {'releases': [{'as_of': entry.as_of.isoformat(), 'rows': entry.records_read, 'url': entry.source_url}
                             for entry in releases], 'registry_available': registry is not None}
    if len(releases) != 2 or not registry:
        return checkpoint, {**coverage, 'comparison': 'waiting_for_two_releases_and_registry'}
    old, new = releases
    if old.as_of >= new.as_of:
        raise ValueError('FNS releases do not contain two ordered snapshot dates')
    marker = {'older': old.fingerprint, 'newer': new.fingerprint, 'registry': registry.fingerprint}
    count = 0 if marker == checkpoint else compare_debt(db, old, new, registry, initial_snapshot)
    return marker, {**coverage, 'comparison': 'complete', 'new_records': count,
                    'registry_scope': 'full' if registry.files_read == registry.files_total else 'sample',
                    'registry_as_of': registry.as_of.isoformat()}
