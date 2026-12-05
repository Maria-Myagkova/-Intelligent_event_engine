"""Ordinary public registry searches, with no CAPTCHA bypass or inferred identity."""
import time
from datetime import timedelta

from .repository import Incoming, digest, save_record

EGRUL = 'https://egrul.nalog.ru/'


def lookup_egrul(db, client, query, now):
    from .identity import recent_record

    key = digest(query)
    previous = recent_record(db, 'egrul', key)
    if previous and now - previous.observed_at < timedelta(days=1):
        return previous.facts
    response = client.post(EGRUL, data={'query': query, 'region': ''}, follow_redirects=False)
    response.raise_for_status()
    payload = response.json()
    if payload.get('captchaRequired'):
        return {'status': 'unavailable', 'reason': 'registry_challenge', 'candidates': []}
    token = payload.get('t')
    if not isinstance(token, str) or not token.isalnum():
        raise ValueError('Registry returned an invalid search token')
    for attempt in range(3):
        reply = client.get(EGRUL + 'search-result/' + token, follow_redirects=False)
        reply.raise_for_status()
        payload = reply.json()
        if not payload.get('status') == 'wait':
            break
        if attempt < 2:
            time.sleep(1)
    if not isinstance(payload.get('rows'), list):
        raise ValueError('Registry search has not returned rows')
    # The result token gives access to the generated extract, so it is deliberately not persisted.
    rows = [{field: item.get(field) for field in ('i', 'o', 'n', 'c', 'r', 'rn', 'k', 'tot')}
            for item in payload['rows'][:20]]
    result = {'status': 'available', 'query': query, 'candidates': rows, 'checked_at': now.isoformat()}
    save_record(db, 'egrul', Incoming(
        external_id=key, kind='registry_search', title='Поиск компании в ЕГРЮЛ/ЕГРИП',
        text=f'Поисковый запрос: {query}', source_url=EGRUL, fetch_url=EGRUL,
        mime_type='application/json', facts=result, raw={},
    ), initial_snapshot=False)
    return result
