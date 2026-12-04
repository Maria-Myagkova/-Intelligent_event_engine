"""Transactional outbox for processing results; no verified bank signals are implied."""
import hashlib
import hmac
import json
from datetime import timedelta
import httpx
from sqlalchemy import select
from .config import settings
from .db import SessionLocal
from .models import Notification, utcnow


def signature(body: bytes) -> str:
    return hmac.new(settings.notification_webhook_secret.get_secret_value().encode(), body, hashlib.sha256).hexdigest()


def deliver_one():
    with SessionLocal.begin() as db:
        item = db.scalar(select(Notification).where(Notification.state == 'pending',
            Notification.next_retry_at <= utcnow()).order_by(Notification.created_at).with_for_update(skip_locked=True).limit(1))
        if item is None:
            return False
        if not settings.notification_webhook_url:
            item.state = 'in_app'
            return True
        item.attempts += 1
        payload = {'notification_id': item.id, 'kind': item.kind, 'document_id': item.document_id, **item.payload}
        body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        try:
            with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
                response = client.post(settings.notification_webhook_url, content=body,
                    headers={'Content-Type': 'application/json', 'X-Radar-Signature': signature(body)})
                response.raise_for_status()
            item.state, item.delivered_at = 'delivered', utcnow()
        except httpx.HTTPError:
            item.state = 'failed' if item.attempts >= 5 else 'pending'
            item.next_retry_at = utcnow() + timedelta(seconds=min(300, 5 * 2 ** item.attempts))
        return True
