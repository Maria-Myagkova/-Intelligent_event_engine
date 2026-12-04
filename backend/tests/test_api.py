import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db import Base, get_db
from app.main import app


@pytest.fixture
def client():
    # SQLite is only an isolated test double; the application runs PostgreSQL.
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    def override_db():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    engine.dispose()


def test_ingestion_dedup_and_empty_feed(client):
    payload = {'title': 'Тестовый документ', 'text': 'ООО «Тест» открыло новый производственный цех.'}
    first = client.post('/api/v1/documents', json=payload)
    second = client.post('/api/v1/documents', json=payload)
    assert first.status_code == 202
    assert not first.json()['duplicate']
    assert second.json()['duplicate'] and second.json()['id'] == first.json()['id']
    assert len(client.get('/api/v1/documents').json()) == 1
    assert client.get('/api/v1/events').json()['items'] == []
    assert client.post(f"/api/v1/documents/{first.json()['id']}/retry").status_code == 409


def test_upload_rejects_bad_format_and_blank_text(client):
    assert client.post('/api/v1/documents/upload', files={'file': ('file.exe', b'hello')}).status_code == 422
    assert client.post('/api/v1/documents', json={'title': 'Blank', 'text': ' ' * 30}).status_code == 422
    assert client.get('/api/v1/events?limit=10000').status_code == 422
    invalid = client.get('/api/v1/events?limit=10000')
    assert invalid.json()['error']['code'] == 'VALIDATION_ERROR'
    assert invalid.json()['correlation_id'] == invalid.headers['X-Correlation-ID']


def test_notification_receiver_signature_and_dedup(client, monkeypatch):
    import json
    from uuid import uuid4
    from pydantic import SecretStr
    from app.config import settings
    from app.notifications import signature
    monkeypatch.setattr(settings, 'notification_webhook_secret', SecretStr('test-webhook-only'))
    body = json.dumps({'notification_id': str(uuid4()), 'kind': 'document_processed'}).encode()
    assert client.post('/api/v1/webhook-receiver', content=body).status_code == 401
    headers = {'X-Radar-Signature': signature(body)}
    first = client.post('/api/v1/webhook-receiver', content=body, headers=headers)
    second = client.post('/api/v1/webhook-receiver', content=body, headers=headers)
    assert first.status_code == 200 and first.json()['duplicate'] is False
    assert second.json()['duplicate'] is True


def test_feedback_does_not_modify_event_verification(client):
    from app.models import Document, Event
    from app.db import get_db
    factory = app.dependency_overrides[get_db]
    with next(factory()) as db:
        doc = Document(title='Test', content_hash='a' * 64, text='Документ для теста обратной связи')
        db.add(doc); db.flush()
        event = Event(document_id=doc.id, event_type='business_expansion', company_name='ООО Тест',
            modality='fact', facts={'event_quote': 'Открыт цех'}, evidence=[], issues=[])
        db.add(event); db.commit(); event_id = event.id
    result = client.post(f'/api/v1/events/{event_id}/feedback', json={'category': 'useful', 'comment': 'Проверил цитату'})
    assert result.status_code == 201
    detail = client.get(f'/api/v1/events/{event_id}').json()
    assert detail['verification'] == 'needs_review' and len(detail['feedback']) == 1
    assert client.get('/api/v1/events?modality=plan').json()['total'] == 0
