"""Full-text RSS supplied by RBC. Source text and publication dates stay together."""
from email.utils import parsedate_to_datetime

from defusedxml.ElementTree import fromstring

from ..documents import HTMLText, MAX_CHARS, normalize
from .feeds import get_feed, web_url
from .repository import Incoming, digest, save_record

RBC_RSS = 'https://rssexport.rbc.ru/rbcnews/news/30/full.rss'
FULL_TEXT = '{https://www.rbc.ru}full-text'


def parse_item(item):
    url = web_url(item.findtext('link'), 'rbc.ru', subdomains=True)
    title = item.findtext('title')
    content = item.findtext(FULL_TEXT)
    if not url or not title or not content:
        raise ValueError('RSS item has no title, publisher URL or full text')
    parser = HTMLText()
    parser.feed(content)
    parser.close()
    body = normalize(title + '\n' + normalize(''.join(parser.parts)))
    if not 20 <= len(body) <= MAX_CHARS:
        raise ValueError('RSS full text is outside document bounds')
    published = parsedate_to_datetime(item.findtext('pubDate') or '')
    if published.tzinfo is None:
        raise ValueError('RSS date has no timezone')
    return Incoming(
        external_id=digest(url), kind='news_text', title=title, text=body,
        source_url=url, fetch_url=RBC_RSS, mime_type='application/rss+xml', published_at=published,
        facts={'publisher': 'РБК', 'text_available': True, 'headline': title,
               'published_at': published.isoformat()},
        raw={'guid': item.findtext('guid'), 'full_text_field': FULL_TEXT}, queue_for_llm=True,
    )


def load_rbc(db, client, settings, checkpoint, initial_snapshot, now):
    response = get_feed(client, RBC_RSS)
    if len(response.content) > 4_000_000:
        raise ValueError('RSS exceeds the source limit')
    items = fromstring(response.content, forbid_dtd=True).findall('./channel/item')
    if not items:
        raise ValueError('RSS has no items')
    added = 0
    invalid = []
    for item in items:
        try:
            record = parse_item(item)
        except (ValueError, TypeError, OverflowError):
            invalid.append((item.findtext('title') or '')[:250])
            continue
        added += save_record(db, 'rbc', record, initial_snapshot)
    return {'feed': RBC_RSS}, {'items': len(items), 'new_records': added,
                               'invalid_items': invalid, 'full_text_from_rss': True}
