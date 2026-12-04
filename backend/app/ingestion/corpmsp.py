"""Public press releases published by the SME Corporation."""
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import select

from ..documents import MAX_CHARS
from ..models import SourceRecord
from .feeds import ArticleBody, page_bytes, web_url
from .repository import Incoming, digest, save_original, save_record

DOMAIN = 'corpmsp.ru'
INDEX_PATH = '/about/press/news/novosti-korporatsii/'
CORP_MSP = 'https://' + DOMAIN + INDEX_PATH
MOSCOW = timezone(timedelta(hours=3))


class ReleaseLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        href = dict(attrs).get('href')
        if not href:
            return
        url = web_url(urljoin(CORP_MSP, href), DOMAIN)
        if url:
            target = urlsplit(url)
            slug = target.path.removeprefix(INDEX_PATH)
            if target.path.startswith(INDEX_PATH) and re.fullmatch(r'[a-z0-9-]+/?', slug):
                self.links.setdefault(CORP_MSP + slug.rstrip('/') + '/', None)


def parse_release(markup):
    head = ArticleBody('page-head__text')
    body = ArticleBody('text-news')
    for parser in (head, body):
        parser.feed(markup)
        parser.close()
    title = head.text().split('\n', 1)[0]
    published = re.search(r'^\d{2}\.\d{2}\.\d{4}\b', head.text(), re.MULTILINE)
    text = body.text()
    if not title or not published or len(text) < 20:
        raise ValueError('SME Corporation release title, date or body is missing')
    day = datetime.strptime(published[0], '%d.%m.%Y').replace(tzinfo=MOSCOW)
    return title, day, text[:MAX_CHARS]


def load_corp_msp(db, client, settings, checkpoint, initial_snapshot, now):
    index, _ = page_bytes(client, CORP_MSP, DOMAIN)
    parser = ReleaseLinks()
    parser.feed(index)
    parser.close()
    if not parser.links:
        raise ValueError('SME Corporation index contains no press releases')

    added = attempts = deferred = 0
    failed = []
    latest = None
    today = now.astimezone(MOSCOW).date().isoformat()
    checked = checkpoint.get('checked', {}) if checkpoint.get('date') == today else {}
    initial_keys = {digest(url) for url in parser.links} if initial_snapshot else set(checkpoint.get('initial_pending', []))
    initial_pending = set()
    current_checks = {}
    for url in parser.links:
        key = digest(url)
        prior = db.scalar(select(SourceRecord).where(
            SourceRecord.source_id == 'corp_msp', SourceRecord.external_id == key,
        ).order_by(SourceRecord.revision.desc()).limit(1))
        if prior and prior.published_at:
            latest = max(filter(None, (latest, prior.published_at)))
        # Check each visible release daily for changes, without downloading it at every poll.
        if prior and prior.document_id and key in checked:
            current_checks[key] = True
            continue
        if attempts >= settings.source_corp_msp_article_limit:
            deferred += 1
            if key in initial_keys:
                initial_pending.add(key)
            continue
        attempts += 1
        try:
            markup, original = page_bytes(client, url, DOMAIN)
            title, published, body = parse_release(markup)
            archived = save_original(settings.source_data_dir, '.html', original)
        except (httpx.HTTPError, ValueError):
            failed.append(url)
            if key in initial_keys:
                initial_pending.add(key)
            continue
        record = Incoming(
            external_id=key, kind='press_release', title=title, text=body,
            source_url=url, fetch_url=url, mime_type='text/html', published_at=published,
            facts={'publisher': 'Корпорация МСП', 'headline': title, 'text_available': True,
                   'publication_date': published.date().isoformat(),
                   'publication_date_precision': 'day'}, raw=archived, queue_for_llm=True,
        )
        added += save_record(db, 'corp_msp', record, key in initial_keys)
        latest = max(filter(None, (latest, published)))
        current_checks[key] = True
    return {'date': today, 'checked': current_checks, 'initial_pending': sorted(initial_pending)}, {
        'items': len(parser.links), 'articles_requested': attempts, 'new_records': added,
        'latest_publication_date': latest.astimezone(MOSCOW).date().isoformat() if latest else None,
        'failed_articles': failed, 'deferred_articles': deferred, 'pages_complete': not deferred,
    }
