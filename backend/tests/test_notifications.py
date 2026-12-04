import json
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db import Base
from app.models import Document, Notification, utcnow
from app import notifications


def setup_outbox(monkeypatch):
    engine = create_engine('sqlite://', poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(notifications, 'SessionLocal', factory)
    with factory.begin() as db:
        doc = Document(title='Test', content_hash='b' * 64, text='Документ для проверки уведомлений')
        db.add(doc); db.flush()
        item = Notification(document_id=doc.id, payload={'title': 'Test'})
        db.add(item); db.flush(); item_id = item.id
    return factory, item_id, engine


def test_failed_delivery_retries_five_times_with_same_id(monkeypatch):
    factory, item_id, engine = setup_outbox(monkeypatch)
    monkeypatch.setattr(notifications.settings, 'notification_webhook_url', 'http://127.0.0.1:8000/test')
    sent_ids = []
    def handler(request):
        sent_ids.append(json.loads(request.content)['notification_id'])
        assert request.headers['X-Radar-Signature'] == notifications.signature(request.content)
        return httpx.Response(503)
    real_client = httpx.Client
    monkeypatch.setattr(notifications.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    for attempt in range(1, 6):
        with factory.begin() as db:
            db.get(Notification, item_id).next_retry_at = utcnow()
        assert notifications.deliver_one()
        with factory() as db:
            item = db.get(Notification, item_id)
            assert item.attempts == attempt
            assert item.state == ('failed' if attempt == 5 else 'pending')
        assert not notifications.deliver_one()
    assert sent_ids == [item_id] * 5
    engine.dispose()


def test_in_app_notification_without_webhook(monkeypatch):
    factory, item_id, engine = setup_outbox(monkeypatch)
    monkeypatch.setattr(notifications.settings, 'notification_webhook_url', '')
    assert notifications.deliver_one()
    with factory() as db:
        item = db.get(Notification, item_id)
        assert item.state == 'in_app' and item.attempts == 0
    engine.dispose()
