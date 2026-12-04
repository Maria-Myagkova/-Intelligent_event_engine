import io
import json
import os
from datetime import date
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import extractor, worker
from app.config import Settings, settings
from app.db import Base, get_db
from app.ingestion import runner
from app.ingestion.feeds import address_key, contracts
from app.llm import OpenAICompatibleClient
from app.main import app
from app.models import Document, Event, SourceRecord, SourceState

INN = '7804155046'
CONTRACT_URL = 'https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber=123'
NEWS_URL = 'https://ria.ru/20261204/test.html'
TITLE = 'Кафе «Пример» открылось в тестовом городе'
BODY = 'Кафе «Пример» открылось в тестовом городе. Это синтетический текст для проверки очереди.'
TENDER = {'purchase_number': '44', 'title': 'Тестовый ремонт', 'legal_regime': '44', 'region': '67',
          'customer_inn': '6703003133', 'contract_results': [{
              'reg_num': '123', 'sign_date': '2026-12-03', 'status': 'execution', 'price': '7498800.00',
              'currency': 'RUB', 'eis_url': CONTRACT_URL, 'legal_entity_suppliers': [{'inn': INN, 'name': 'ООО Тест'}],
          }]}


def test_supplier_party_and_exact_building():
    row, = contracts(TENDER, 'https://sprosradar.ru/api/tenders', date(2026, 12, 1))
    assert row.inn == INN and row.facts['amount'] == '7498800'
    assert row.facts['supplier_inn'] != TENDER['customer_inn']
    assert list(contracts({**TENDER, 'contract_results': []}, 'https://sprosradar.ru/api/tenders', date(2026, 12, 1))) == []
    assert address_key('Москва', 'пр-т Мира 119с518') == address_key('Москва', 'проспект Мира, 119, строение 518')
    assert address_key('Москва', 'проспект Мира, 119, строение 18') != address_key('Москва', 'проспект Мира, 119, строение 518')


def test_current_search_schema_preserves_notices_without_claiming_contracts(monkeypatch):
    from datetime import datetime, timezone
    from app.ingestion import feeds
    saved = []
    notice = {key: value for key, value in TENDER.items() if key != 'contract_results'}
    notice.update(eis_url=CONTRACT_URL, customer_name='Заказчик', price='1000', currency='RUB',
                  links=[{'url': CONTRACT_URL, 'name': 'Проект контракта', 'doc_kind_code': 'CP'}])
    def handler(request):
        assert request.url.params['query'] == 'ремонт'
        assert 'q' not in request.url.params
        return httpx.Response(200, json={'results': [notice], 'next_cursor': None})
    monkeypatch.setattr(feeds, 'save_record', lambda db, source, row, initial: saved.append(row) or True)
    cfg = settings.model_copy(update={'source_eis_query': 'ремонт', 'source_eis_pages': 1})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        _, coverage = feeds.load_contracts(None, client, cfg, {}, True, datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert coverage['contract_details_available'] is False
    assert coverage['contracts_found'] == 0 and coverage['new_notice_records'] == 1
    assert saved[0].kind == 'procurement_notice' and saved[0].inn is None
    assert not saved[0].queue_for_llm and saved[0].facts['supplier_inn'] is None
    assert saved[0].facts['document_links'][0]['kind'] == 'CP'
    assert 'query=' in saved[0].fetch_url


def test_source_configuration_rejects_unknown_source():
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match='SOURCE_ENABLED'):
        Settings(_env_file=None, source_enabled='not-a-source')


def archive(xml):
    memory = io.BytesIO()
    with ZipFile(memory, 'w') as bundle:
        bundle.writestr('records.xml', xml)
    return memory.getvalue()


def debt(doc, day, amount):
    return archive(f'<Файл КолДок="1"><Документ ИдДок="d{doc}" ДатаДок="{doc}" ДатаСост="{day}">'
                   f'<СведНП ИННЮЛ="{INN}" НаимОрг="ООО Тест"/>'
                   f'<СведНедоим СумНедНалог="{amount}" СумПени="0" СумШтраф="0" ОбщСумНедоим="{amount}"/>'
                   '</Документ></Файл>')


@pytest.fixture
def postgres(monkeypatch):
    if not os.environ.get('RADAR_TEST_POSTGRES'):
        pytest.skip('RADAR_TEST_POSTGRES enables the isolated PostgreSQL integration test')
    admin = create_engine(settings.database_url)
    schema = 'data_test_' + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_engine(settings.database_url, connect_args={'options': f'-c search_path={schema}'})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)

    def override_db():
        with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    monkeypatch.setattr(runner, 'engine', engine)
    monkeypatch.setattr(runner, 'SOURCE_LOCK_BASE', int(schema[-12:], 16))
    monkeypatch.setattr(worker, 'SessionLocal', factory)
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()


def test_sources_to_postgres_and_deepseek(postgres, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 4, 17, tzinfo=timezone.utc)
    monkeypatch.setattr(runner, 'utcnow', lambda: now)
    monkeypatch.setattr(settings, 'source_registry_max_files', 0)
    monkeypatch.setattr(settings, 'source_data_dir', str(tmp_path))
    monkeypatch.setattr(settings, 'source_ria_article_text', True)
    failed = set()
    registry_zip = archive(
        f'<Файл КолДок="1"><Документ ИдДок="reg" ДатаСост="10.11.2026" КатСубМСП="1" ДатаВклМСП="10.07.2019">'
        f'<ОргВклМСП ИННЮЛ="{INN}" ОГРН="1195081041650" НаимОрг="ООО Тест"/>'
        '<СведМН КодРегион="78"/><СвОКВЭД><СвОКВЭДОсн КодОКВЭД="56.10"/></СвОКВЭД></Документ></Файл>'
    )
    releases = {
        'data-10112026-structure-12052026.zip': registry_zip,
        'data-20261025-structure-20181201.zip': debt('25.10.2026', '01.10.2026', '100'),
        'data-20261125-structure-20181201.zip': debt('25.11.2026', '01.11.2026', '7140.43'),
    }
    namespaces = {
        '7707329152-rsmp': ('12052026', [next(iter(releases))]),
        '7707329152-debtam': ('20181201', list(releases)[1:]),
    }
    fields = ('Документ', 'ИННЮЛ', 'ИННФЛ', 'КатСубМСП', 'ДатаСост', 'ОбщСумНедоим')
    xsd = '<schema>' + ''.join(f'<element name="{field}"/>' for field in fields) + '</schema>'

    def public(request):
        path = request.url.path.strip('/')
        filename = path.rsplit('/', 1)[-1]
        host = request.url.host
        if host in failed:
            return httpx.Response(503)
        if filename in namespaces:
            version, zips = namespaces[filename]
            links = [f'<a href="https://file.nalog.ru/{path}/{name}">{name}</a>' for name in
                     [*zips, f'structure-{version}.xsd']]
            return httpx.Response(200, text=''.join(links))
        if filename.endswith('.xsd'):
            return httpx.Response(200, text=xsd)
        if filename in releases:
            return httpx.Response(200, headers={'etag': '"1"'}, content=releases[filename] if request.method == 'GET' else b'')
        if host == 'sprosradar.ru':
            assert request.url.params['region'] == '67'
            return httpx.Response(200, json={'results': [TENDER], 'next_cursor': None})
        if host == 'opendata.trudvsem.ru':
            vacancy = {'id': 'test-id', 'vac_url': 'https://trudvsem.ru/vacancy/card/test',
                       'job-name': 'Повар', 'creation-date': '2026-11-19', 'date_modify': '2026-12-04T13:00:00+03:00',
                       'company': {'name': 'ООО Тест', 'inn': INN, 'email': 'private@example.test'}, 'work_places': 3}
            start = request.url.params['modifiedFrom']
            items = [{'vacancy': vacancy}] if start < '2026-12-04T10:00:00Z' else []
            return httpx.Response(200, json={'status': '200', 'meta': {'total': len(items), 'limit': 100},
                                             'results': {'vacancies': items}})
        if host == 'ria.ru':
            if filename == 'test.html':
                return httpx.Response(200, text=f'<div class="article__text">{BODY}</div>')
            return httpx.Response(200, text=f'<rss><channel><item><title>{TITLE}</title>'
                                            f'<link>{NEWS_URL}</link></item></channel></rss>')
        raise AssertionError(request.url)

    selected = ['sme_registry', 'fns_debt', 'eis', 'trudvsem', 'ria']
    with httpx.Client(transport=httpx.MockTransport(public)) as public_client:
        assert set(runner.poll(selected, force=True, client=public_client).values()) == {'ok'}
        assert runner.poll(selected, force=False, client=public_client) == dict.fromkeys(selected, 'not_due')
        assert set(runner.poll(selected, force=True, client=public_client).values()) == {'ok'}
        failed.add('sprosradar.ru')
        assert runner.poll(['eis'], force=True, client=public_client)['eis'] == 'error'

    notice = tmp_path / 'notice.json'
    notice.write_text(json.dumps({'notice_id': 'example', 'notice_date': '2026-12-01',
                                  'location_name': 'Пример', 'city': 'Москва', 'address': 'проспект Мира 119 стр. 518',
                                  'applicant_inn': INN, 'applicant_name': 'ООО Тест'}))
    assert runner.import_notice(notice) == 'ok'
    assert runner.import_notice(notice) == 'ok'
    with Session(postgres) as db:
        assert db.scalar(select(func.count()).select_from(SourceRecord)) == 5
        pending = db.scalar(select(Document))
        assert pending.status == 'queued' and pending.source_id == 'ria'
        assert db.scalar(select(SourceRecord).where(SourceRecord.kind == 'news_candidate')).document_id == pending.id
        assert db.get(SourceState, 'eis').last_success_at is not None

    def model(request):
        payload = json.loads(request.content)
        assert payload['model'] == 'deepseek-v4.1-flash'
        assert any(BODY in message['content'] for message in payload['messages'])
        with Session(postgres) as db:
            assert db.scalar(select(SourceRecord).where(SourceRecord.kind == 'news_candidate')) is not None
        candidate = dict(
            event_type='business_expansion', event_quote=TITLE + '.', subject={'value': 'Кафе «Пример»', 'quote': TITLE},
            subject_role='company', inn=None, modality='fact', stage=None, event_date=None,
            amount=None, currency=None, advance_percent=None, payment_days=None,
        )
        return httpx.Response(200, json={'model': payload['model'], 'choices': [
            {'message': {'content': json.dumps({'events': [candidate]}, ensure_ascii=False)}, 'finish_reason': 'stop'}]})

    config = Settings(_env_file=None, llm_provider='openai_compatible', llm_api_key=SecretStr('test-only'))
    monkeypatch.setattr(extractor, 'get_client', lambda: OpenAICompatibleClient(config, httpx.MockTransport(model)))
    assert worker.process_one()
    assert not worker.process_one()
    with Session(postgres) as db:
        extracted = db.scalar(select(Event))
        assert extracted.verification == 'needs_review' and extracted.inn is None

    with TestClient(app) as api:
        rows = api.get('/api/v1/source-records').json()['items']
        debt_row = next(row for row in rows if row['source_id'] == 'fns_debt')
        assert debt_row['facts']['change_kopecks'] == 704043
        assert debt_row['source_as_of'] == '2026-11-01'
        assert debt_row['company_resolution']['status'] == 'resolved'
        contract = next(row for row in rows if row['source_id'] == 'eis')
        assert contract['inn'] == INN and contract['initial_snapshot']
        assert contract['document_id'] is None
        vacancy = next(row for row in rows if row['source_id'] == 'trudvsem')
        detail = api.get('/api/v1/source-records/' + vacancy['id']).json()
        assert detail['facts']['created_on'] == '2026-11-19' and 'email' not in detail['raw']['company']
        assert api.get('/api/v1/sources/ervk/lookup', params={'city': 'Москва', 'address': 'пр-т Мира 119с518'}).json()['status'] == 'matched'
        assert api.get('/api/v1/sources/ervk/lookup', params={'city': 'Москва', 'address': 'пр-т Мира 119с18'}).json()['status'] == 'not_found'
        statuses = api.get('/api/v1/sources/status').json()
        assert next(row for row in statuses if row['id'] == 'eis')['status'] == 'error'
        assert api.get('/api/v1/events').json()['total'] == 1
    failed.clear()
    with httpx.Client(transport=httpx.MockTransport(public)) as public_client:
        assert runner.poll(['eis'], force=True, client=public_client)['eis'] == 'ok'
    with Session(postgres) as db:
        state = db.get(SourceState, 'eis')
        assert state.error is None and state.failures == 0
        assert db.scalar(select(func.count()).select_from(SourceRecord).where(SourceRecord.source_id == 'eis')) == 1

    approved = tmp_path / 'contract.txt'
    approved.write_text('Проверочный текст договора. Оплата производится через тридцать дней.')
    assert runner.import_text('eis', approved, CONTRACT_URL, '123:' + INN) == 'ok'
    assert runner.import_text('eis', approved, CONTRACT_URL, '123:' + INN) == 'ok'
    with Session(postgres) as db:
        row = db.scalar(select(SourceRecord).where(SourceRecord.kind == 'contract_text'))
        assert row.facts['related_external_id'] == '123:' + INN
        assert (tmp_path / row.raw['original_file']).read_bytes() == approved.read_bytes()
        assert db.get(Document, row.document_id).status == 'queued'
        assert db.scalar(select(func.count()).select_from(SourceRecord).where(SourceRecord.kind == 'contract_text')) == 1
