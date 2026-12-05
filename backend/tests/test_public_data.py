from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend.mvp.export_real import debt_panel
from backend.mvp.main import create_app
from backend.mvp.public_feeds import naurr_case, resolve_directory_company


def test_directory_does_not_assign_same_legal_name_in_another_region():
    data = {'dtQueryEnd': '2026-12-05', 'rowCount': 1, 'data': [
        {'name_ex': 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ «ТЕСВЕЛ»', 'regioncode': '63',
         'inn': '6311185330', 'category': 1, 'is_active': 1},
    ]}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data))) as http:
        entry = {'name': 'ООО «Тесвел»', 'region': 'г. Москва'}
        assert resolve_directory_company(http, entry) is None
        entry['region'] = 'Самарская область'
        assert resolve_directory_company(http, entry).inn == '6311185330'


def test_case_without_identified_company_remains_context():
    body = '<div class="t-redactor__text">' + 'Заказчик запустил производственную роботизированную линию для сварки. ' * 3 + '</div>'
    payload = {'post': {'uid': 'example', 'title': 'Запуск сварочной линии', 'text': body}}
    summary = {'uid': 'example', 'published': '2026-12-03 16:31:04',
               'url': 'https://robotunion.ru/projects/robotizationcases/tpost/example-line'}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as http:
        event = naurr_case(http, summary, {})
    assert event.scope == 'market' and event.stage == 'context'
    assert event.occurred is None and event.evidence[0]['url'] == summary['url']


def test_missing_debt_record_does_not_become_a_zero_balance():
    releases = [
        {'source_as_of': '2026-10-01', 'published_at': '2026-10-25', 'xml_files': 2,
         'source_url': 'https://example.org/October', 'scanned_inns': ['1', '2'], 'observed_inns': ['1']},
        {'source_as_of': '2026-11-01', 'published_at': '2026-11-25', 'xml_files': 2,
         'source_url': 'https://example.org/November', 'scanned_inns': ['1'], 'observed_inns': []},
    ]
    item, = debt_panel([], releases)
    assert item['next_listed'] == 0
    assert item['next_published_balance'] is None and item['debt_grew'] is None
    assert item['label_known_on'] > item['available_on']


def test_real_backfill_available_on_empty_database(tmp_path):
    with TestClient(create_app(Path(tmp_path), live=False)) as client:
        feed = client.get('/api/v1/radar/events', params={'query': 'сварк', 'limit': 100}).json()
        assert feed['total'] > 0
        assert all(not row.get('synthetic_company_id') and row['source']['url'] for row in feed['items'])
        assert client.get('/api/v1/radar/events').json()['total'] >= 50
        assert client.get('/api/v1/radar/notifications').json()['unread'] == 0
