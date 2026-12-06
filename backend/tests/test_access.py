import sqlite3

from fastapi.testclient import TestClient

from backend.app.domain.models import Event
from backend.app.main import create_app


ACCESS = '/api/v1/access'
EVENTS = '/api/v1/radar/events'
ADMIN = 'test-admin-key-with-enough-entropy-length'


def test_admin_issues_employee_key_and_revokes_existing_session(tmp_path):
    app = create_app(tmp_path, live=False, seed=False, admin_key=ADMIN)
    with TestClient(app) as admin:
        employee = TestClient(app)
        assert employee.get(EVENTS).status_code == 401
        assert employee.get(f'{ACCESS}/keys').status_code == 401
        assert employee.post(f'{ACCESS}/login', json={'key': ADMIN}).status_code == 401
        assert admin.post(f'{ACCESS}/login', json={'key': 'RADAR_ADMIN_KEY', 'admin': True}).status_code == 401
        signed_in = admin.post(f'{ACCESS}/login', json={'key': f' RADAR_ADMIN_KEY="{ADMIN}"\n', 'admin': True})
        assert signed_in.json()['role'] == 'admin'
        assert 'HttpOnly' in signed_in.headers['set-cookie']
        assert 'SameSite=strict' in signed_in.headers['set-cookie']
        assert signed_in.headers['cache-control'] == 'no-store'

        issued = admin.post(f'{ACCESS}/keys', json={'label': 'Менеджер пилота'})
        assert issued.status_code == 201
        key = issued.json()
        entries = admin.get(f'{ACCESS}/keys').json()
        assert entries[0]['id'] == key['id']
        assert 'key' not in entries[0] and 'token_hash' not in entries[0]
        with sqlite3.connect(tmp_path / 'radar.sqlite3') as db:
            assert db.execute('SELECT token_hash FROM access_keys').fetchone()[0] != key['key']

        assert employee.post(f'{ACCESS}/login', json={'key': key['key']}).json()['role'] == 'employee'
        assert employee.get(EVENTS).status_code == 200
        assert employee.get(f'{ACCESS}/keys').status_code == 403
        assert employee.post(f'{ACCESS}/keys', json={'label': 'Второй ключ'}).status_code == 403
        assert admin.delete(f"{ACCESS}/keys/{key['id']}").status_code == 200
        assert employee.get(EVENTS).status_code == 401
        assert employee.post(f'{ACCESS}/login', json={'key': key['key']}).status_code == 401
        assert admin.post(f'{ACCESS}/logout').json()['role'] == 'anonymous'
        assert admin.get(f'{ACCESS}/keys').status_code == 401


def test_demo_uses_public_snapshot_and_blocks_mutations(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False, admin_key=ADMIN)) as client:
        client.app.state.store.add(Event('employee-only', 'deployment', 'Внутреннее событие', '', 'ПСБ',
                                         'https://example.com/internal', '2026-12-05'), notify=False)
        assert client.post(f'{ACCESS}/demo').json()['role'] == 'demo'
        assert client.get(EVENTS).json()['total'] >= 50
        assert client.get(f'{EVENTS}/employee-only').status_code == 404
        assert client.get('/api/v1/radar/companies/5905062274/history').status_code == 200
        companies = client.get('/api/v1/radar/companies')
        assert companies.status_code == 200 and companies.json()['items']
        portfolio = client.get('/api/v1/radar/companies/5905062274/products')
        assert portfolio.status_code == 200 and portfolio.json()['products']
        assert client.get('/api/v1/radar/notifications').status_code == 403
        assert client.get('/api/v1/radar/ml/benchmark').status_code == 200
        assert client.get('/api/v1/radar/ml/trigger-benchmark').json()['target_count'] == 113
        assert client.post('/api/v1/radar/ml/publication', json={'title': 'Новости робототехники'}).status_code == 403
        assert client.post('/api/v1/radar/refresh').status_code == 403
        assert client.post('/api/v1/radar/company-checks/employee-only').status_code == 403
        assert client.get(f'{ACCESS}/keys').status_code == 403
        assert client.get(f'{EVENTS}?mode=synthetic').json()['total'] == client.get(EVENTS).json()['total']


def test_cross_origin_login_is_blocked_and_https_cookie_is_secure(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False, admin_key=ADMIN), base_url='https://radar.test') as client:
        assert client.post(f'{ACCESS}/login', headers={'Origin': 'https://other.test'},
                           json={'key': ADMIN, 'admin': True}).status_code == 403
        response = client.post(f'{ACCESS}/login', headers={'Origin': 'https://radar.test'},
                               json={'key': ADMIN, 'admin': True})
        assert response.json()['role'] == 'admin'
        assert 'Secure' in response.headers['set-cookie']


def test_configured_public_origin_works_behind_reverse_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv('RADAR_PUBLIC_ORIGIN', 'https://radar.example.com')
    with TestClient(create_app(tmp_path, live=False, seed=False), base_url='http://internal:3000') as client:
        assert client.post(f'{ACCESS}/demo', headers={'Origin': 'https://radar.example.com'}).status_code == 200
        assert client.post(f'{ACCESS}/demo', headers={'Origin': 'https://other.example.com'}).status_code == 403
        assert client.post(f'{ACCESS}/demo', headers={'Origin': 'https://radar.example.com.evil.test'}).status_code == 403


def test_public_demo_without_cookies_stays_read_only(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False)) as client:
        headers = {'X-Radar-Demo': '1'}
        assert client.get(f'{ACCESS}/session', headers=headers).json()['role'] == 'demo'
        assert client.get(EVENTS, headers=headers).json()['total'] >= 50
        assert client.get(f'{ACCESS}/keys', headers=headers).status_code == 403
        assert client.post('/api/v1/radar/refresh', headers=headers).status_code == 403
        assert client.get(EVENTS).status_code == 401
