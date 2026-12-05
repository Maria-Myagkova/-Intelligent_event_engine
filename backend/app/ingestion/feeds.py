"""Incremental public feeds and evidence from manually checked notices."""
import re
import unicodedata
from decimal import InvalidOperation
from time import sleep

import httpx
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

from defusedxml.ElementTree import fromstring
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..documents import normalize
from ..models import SourceRecord
from ..verification import valid_inn
from .repository import Incoming, digest, name_key, save_original, save_record

EIS_API = 'https://sprosradar.ru/api/tenders'
VACANCIES_API = 'https://opendata.trudvsem.ru/api/v1/vacancies'
RIA_RSS = 'https://ria.ru/export/rss2/archive/index.xml'
ERVK = 'https://ervk.gov.ru/public/notices'
RIA_RULES = 'https://ria.ru/docs/about/copyright.html'


def get_feed(client, url, params=None):
    for attempt in range(3):
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            if attempt == 2 or exc.response.status_code not in {408, 429, 500, 502, 503, 504}:
                raise
        except httpx.TransportError:
            if attempt == 2:
                raise
        sleep(2 ** attempt)


def web_url(value, domain, subdomains=False):
    if not isinstance(value, str):
        return None
    target = urlsplit(value)
    hostname = target.hostname or ''
    if target.scheme != 'https' or target.netloc.lower() != hostname:
        return None
    if hostname == domain or subdomains and hostname.endswith('.' + domain):
        return urlunsplit((target.scheme, target.netloc, target.path, target.query, ''))
    return None


def parse_datetime(value):
    if value is None:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('A source timestamp is missing its timezone')
    return stamp


def money(value):
    if value is None:
        return None
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError('Invalid procurement price')
    return format(amount.normalize(), 'f')


def contracts(tender, fetch_url, earliest):
    purchase = tender.get('purchase_number')
    if not purchase:
        return
    for contract in tender.get('contract_results') or ():
        contract_id = contract.get('reg_num')
        day = date.fromisoformat(contract['sign_date']) if contract.get('sign_date') else None
        stage = contract.get('status') or contract.get('current_contract_stage')
        if not contract_id or (day and day < earliest):
            continue
        source_url = (web_url(contract.get('eis_url'), 'zakupki.gov.ru')
                      or web_url(tender.get('eis_url'), 'zakupki.gov.ru'))
        if source_url is None:
            continue
        products = contract.get('contract_products') or []
        codes = sorted({row['okpd2'] for row in products if row.get('okpd2')} | set(tender.get('okpd2') or []))
        subject = tender.get('title') or 'Предмет контракта не указан'
        groups = ('legal_entity_suppliers', 'individual_entrepreneur_suppliers')
        for group in groups:
            for supplier in contract.get(group) or ():
                inn = supplier.get('inn')
                if not isinstance(inn, str) or not valid_inn(inn):
                    continue
                supplier_name = supplier.get('short_name') or supplier.get('name') or supplier.get('full_name')
                facts = {
                    'purchase_number': str(purchase), 'contract_number': str(contract_id),
                    'signed_on': day.isoformat() if day else None,
                    'stage': stage, 'stage_code': contract.get('current_contract_stage'),
                    'supplier_inn': inn, 'supplier_name': supplier_name, 'subject': subject,
                    'amount': money(contract.get('price')), 'currency': contract.get('currency'),
                    'customer_region': tender.get('region'), 'okpd2': codes, 'law': tender.get('legal_regime'),
                    'provider_includes_contract_text': False,
                    'evidence': {'supplier_inn': f'contract_results[reg_num={contract_id}]/{group}[inn={inn}]/inn',
                                 'stage': 'contract_results/status', 'amount': 'contract_results/price',
                                 'signed_on': 'contract_results/sign_date'},
                }
                signed = f' Дата подписания: {day:%d.%m.%Y}.' if day else ''
                summary = f'Контракт {contract_id}. Поставщик: {supplier_name or "название отсутствует"}, ИНН {inn}. {subject}.{signed}'
                raw_contract = {key: contract.get(key) for key in (
                    'reg_num', 'contract_number', 'status', 'current_contract_stage', 'sign_date',
                    'price', 'currency', 'eis_url', 'contract_products',
                )}
                raw_contract[group] = [supplier]
                yield Incoming(
                    external_id=f'{contract_id}:{inn}', kind='procurement_contract', title=subject,
                    text=summary, source_url=source_url, fetch_url=fetch_url, mime_type='application/json',
                    facts=facts, raw={'purchase_number': purchase, 'contract': raw_contract},
                    inn=inn,
                )


def procurement_notice(tender, fetch_url):
    """Retain notice evidence without inventing a signed contract or supplier."""
    purchase = str(tender.get('purchase_number') or '')
    url = web_url(tender.get('eis_url') or tender.get('canonical_url'), 'zakupki.gov.ru')
    if not purchase or not url:
        return None
    links = []
    for link in tender.get('links') or []:
        if target := web_url(link.get('url'), 'zakupki.gov.ru'):
            links.append({'url': target, 'name': link.get('name'), 'kind': link.get('doc_kind_code'),
                          'kind_name': link.get('doc_kind_name')})
    title = tender.get('title') or 'Извещение о закупке'
    try:
        published = parse_datetime(tender.get('source_published_at'))
    except (TypeError, ValueError):
        published = None
    facts = {'purchase_number': purchase, 'customer_inn': tender.get('customer_inn'),
             'customer_name': tender.get('customer_name'), 'supplier_inn': None,
             'notice_price': money(tender.get('price')), 'currency': tender.get('currency'),
             'notice_state': tender.get('status'), 'law': tender.get('legal_regime'),
             'document_links': links, 'contract_details_available': False,
             'attribution': tender.get('attribution'), 'native_version': tender.get('source_version'),
             'source_published_at': published.isoformat() if published else None}
    for key in ('application_deadline', 'delivery_term', 'delivery_places', 'purchase_objects',
                'application_guarantee', 'contract_guarantee', 'participant_requirements',
                'placing_way', 'package_complete'):
        facts[key] = tender.get(key)
    return Incoming(external_id='notice:' + purchase, kind='procurement_notice', title=title,
        text=f'Извещение о закупке {purchase}. {title}. Заказчик: {tender.get("customer_name") or "не указан"}. '
             'Сведения о подписанном контракте и поставщике в ответе API отсутствуют.',
        source_url=url, fetch_url=fetch_url, mime_type='application/json', facts=facts, published_at=published,
        raw={k: tender.get(k) for k in ['purchase_number', 'source_version', 'source_published_at',
            'title', 'customer_inn', 'customer_name', 'price', 'currency', 'links', 'attribution',
            'application_deadline', 'delivery_term', 'delivery_places', 'purchase_objects',
            'application_guarantee', 'contract_guarantee', 'participant_requirements',
            'placing_way', 'package_complete']})


def load_contracts(db, client, settings, checkpoint, initial_snapshot, now):
    earliest = (now - timedelta(days=settings.source_eis_lookback_days)).date()
    params = {'law': '44', 'region': settings.source_eis_region, 'state': 'all',
              'sort': 'published', 'limit': 100, 'query': settings.source_eis_query}
    found, added, inspected, invalid, cursor, seen_cursors = 0, 0, 0, 0, None, set()
    missing_details = notice_records = 0
    for _ in range(settings.source_eis_pages):
        response = get_feed(client, EIS_API, {**params, **({'cursor': cursor} if cursor else {})})
        body = response.json()
        results = body['results']
        if not isinstance(results, list):
            raise ValueError('Unexpected procurement search response')
        inspected += len(results)
        for tender in results:
            origin = str(response.url)
            try:
                if not isinstance(tender.get('contract_results'), list):
                    missing_details += 1
                    notice = procurement_notice(tender, origin)
                    if notice:
                        created = save_record(db, 'eis', notice, initial_snapshot)
                        notice_records += int(created)
                        added += int(created)
                    continue
                parsed = list(contracts(tender, origin, earliest))
            except (TypeError, ValueError, InvalidOperation):
                invalid += 1
                continue
            for record in parsed:
                found += 1
                added += save_record(db, 'eis', record, initial_snapshot)
        cursor = body.get('next_cursor')
        if not cursor:
            break
        if cursor in seen_cursors:
            raise ValueError('Procurement API returned a repeated cursor')
        seen_cursors.add(cursor)
    return {'scanned_at': now.isoformat()}, {
        'provider': 'СпросРадар', 'origin': 'ЕИС', 'region_role': 'customer_region',
        'region': settings.source_eis_region, 'query': settings.source_eis_query,
        'signed_since': earliest.isoformat(), 'notices_scanned': inspected, 'contracts_found': found,
        'new_records': added, 'invalid_notices': invalid, 'truncated': bool(cursor), 'market_complete': body.get('market_complete'),
        'new_notice_records': notice_records, 'notices_without_contract_details': missing_details,
        'contract_details_available': missing_details == 0 if inspected else None,
        'source_updates_delayed': (body.get('freshness') or {}).get('source_updates_delayed'),
    }


def vacancy_record(item, fetch_url):
    card = item['vacancy']
    company = card.get('company') or {}
    inn = company.get('inn')
    if not isinstance(inn, str) or not valid_inn(inn):
        inn = None
    vacancy_id = card['id']
    created = date.fromisoformat(card['creation-date']) if card.get('creation-date') else None
    modified = parse_datetime(card.get('date_modify'))
    job = card.get('job-name') or 'Вакансия без названия'
    source_url = web_url(card.get('vac_url'), 'trudvsem.ru', subdomains=True)
    if not vacancy_id or not source_url:
        raise ValueError('Vacancy has no public identity')
    employer = company.get('name')
    company_fields = {key: company.get(key) for key in ('inn', 'ogrn', 'companycode', 'name')}
    facts = {
        'vacancy_id': vacancy_id, 'job_title': job, 'company_name': employer, 'company_ogrn': company.get('ogrn'),
        'work_region': card.get('region'), 'work_places': card.get('work_places'),
        'created_on': created.isoformat() if created else None,
        'publication_date_precision': 'day' if created else None,
        'modified_at': modified.isoformat() if modified else None,
        'responsibilities': card.get('duty'), 'qualification': card.get('qualification'),
        'industry': card.get('category'), 'employment': card.get('employment'),
        'schedule': card.get('schedule'), 'salary_min': card.get('salary_min'),
        'salary_max': card.get('salary_max'),
        'evidence': {'employer': 'vacancy/company/inn', 'created_on': 'vacancy/creation-date',
                     'modified_at': 'vacancy/date_modify'},
    }
    raw = {key: card.get(key) for key in (
        'id', 'creation-date', 'date_modify', 'job-name', 'region', 'work_places', 'vac_url', 'source',
        'duty', 'qualification', 'category', 'employment', 'schedule', 'salary_min', 'salary_max',
    )}
    raw['company'] = company_fields
    return Incoming(
        external_id=vacancy_id, kind='vacancy_observed', title=job,
        text=f'Вакансия «{job}». Работодатель: {employer or "не указан"}. Дата создания: {created or "не указана"}.',
        source_url=source_url, fetch_url=fetch_url, mime_type='application/json', facts=facts, raw=raw,
        inn=inn, published_at=datetime.combine(created, datetime.min.time(),
            tzinfo=timezone(timedelta(hours=3))) if created else None,
    )


def load_vacancies(db, client, settings, checkpoint, initial_snapshot, now):
    url = f'{VACANCIES_API}/region/{settings.source_vacancy_region}'
    if checkpoint.get('region') != settings.source_vacancy_region:
        checkpoint = {}
        initial_snapshot = True
    lower = parse_datetime(checkpoint.get('lower'))
    upper = parse_datetime(checkpoint.get('upper'))
    if lower is None or upper is None:
        lower = parse_datetime(checkpoint.get('through')) or now - timedelta(days=1)
        lower -= timedelta(minutes=5)  # Re-read the boundary to absorb reordering.
        upper = min(now, lower + timedelta(days=1, minutes=5))
    offset = checkpoint.get('offset', 0)
    initial_snapshot = checkpoint.get('initial_window', initial_snapshot)
    count = added = invalid = 0
    complete = False
    for _ in range(settings.source_vacancy_pages):
        response = get_feed(client, url, {
            'modifiedFrom': lower.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'modifiedTo': upper.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'limit': 30, 'offset': offset,
        })
        body = response.json()
        if body.get('status') not in (200, '200'):
            raise ValueError('Vacancies API returned an unsuccessful status')
        total = int(body['meta']['total'])
        items = body['results'].get('vacancies', [] if total == 0 else None)
        if not isinstance(items, list):
            raise ValueError('Vacancies API did not return a list for a nonempty window')
        for item in items:
            try:
                record = vacancy_record(item, str(response.url))
                stamp = parse_datetime(record.facts['modified_at'])
            except (KeyError, TypeError, ValueError):
                invalid += 1
                continue
            if stamp is None or not lower <= stamp <= upper:
                raise ValueError('Vacancies API returned a card outside the requested time window')
            added += save_record(db, 'trudvsem', record, initial_snapshot)
            count += 1
        offset += 1
        limit = int(body['meta'].get('limit') or 100)
        if not items or offset * limit >= total:
            complete = True
            break
    marker = {'region': settings.source_vacancy_region}
    if complete:
        marker['through'] = upper.isoformat()
    else:
        marker.update(lower=lower.isoformat(), upper=upper.isoformat(), offset=offset, initial_window=initial_snapshot)
    return marker, {'region': settings.source_vacancy_region, 'from': lower.isoformat(), 'to': upper.isoformat(),
                    'pages_complete': complete, 'cards_seen': count, 'invalid_cards': invalid, 'new_records': added}


class ArticleBody(HTMLParser):
    def __init__(self, container='article__text'):
        super().__init__(convert_charrefs=True)
        self.container = container
        self.depth = 0
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get('class') or '').split()
        if tag == 'div' and (self.depth or self.container in classes):
            self.depth += 1
        if tag in {'script', 'style'}:
            self.hidden += 1
        if self.depth and not self.hidden and tag in {'p', 'br', 'h1', 'h2', 'h3', 'li', 'tr'}:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'script', 'style'} and self.hidden:
            self.hidden -= 1
        if tag == 'div' and self.depth:
            self.depth -= 1
            if not self.depth:
                self.parts.append('\n')
        if self.depth and not self.hidden and tag in {'p', 'h1', 'h2', 'h3', 'li', 'td'}:
            self.parts.append('\n')

    def handle_data(self, data):
        if self.depth and not self.hidden:
            self.parts.append(data)


    def text(self):
        return '\n'.join(line for line in (normalize(line) for line in ''.join(self.parts).splitlines()) if line)


def page_bytes(client, url, domain, *, subdomains=False):
    url = web_url(url, domain, subdomains)
    if url is None:
        raise ValueError('Invalid publisher URL')
    for _ in range(4):
        with client.stream('GET', url, follow_redirects=False) as response:
            if response.is_redirect:
                url = web_url(urljoin(url, response.headers.get('location', '')), domain, subdomains)
                if url is None:
                    raise ValueError('Article redirected outside the configured publisher')
                continue
            response.raise_for_status()
            chunks, length = [], 0
            for chunk in response.iter_bytes(65536):
                length += len(chunk)
                if length > 4_000_000:
                    raise ValueError('Publisher HTML exceeds expected length')
                chunks.append(chunk)
            html = b''.join(chunks)
            return html.decode(response.encoding or 'utf-8', errors='replace'), html
    raise ValueError('Too many publisher redirects')


def article_text(client, url):
    markup, html = page_bytes(client, url, 'ria.ru', subdomains=True)
    parser = ArticleBody()
    parser.feed(markup)
    parser.close()
    body = parser.text()
    if len(body) < 20:
        raise ValueError('RIA article text not found')
    return body[:200000], html


OPENING_WORDS = re.compile(r'откр|запусти|начал[аи]? работу', re.IGNORECASE)
LOCATION_WORDS = re.compile(r'кафе|магазин|ресторан|кофейн|чайная|торгов\w* точ', re.IGNORECASE)
BUSINESS_NEWS = re.compile(
    r'контракт|договор|тендер|аукцион|закуп|постав|взыск|банкрот|недоим|задолж|'
    r'бизнес|предпринимател|предприяти|производств|завод|фабрик|цех|филиал|'
    r'инвест|экспорт|импорт|сбыт|маркетплейс|дочерн|капитал|реорганизац|'
    r'поглощен|слияни|ваканси|найм|лизинг|субсиди|програм\w* поддерж|мал\w*\s+компан',
    re.IGNORECASE,
)


def load_ria(db, client, settings, checkpoint, initial_snapshot):
    response = get_feed(client, RIA_RSS)
    root = fromstring(response.content, forbid_dtd=True)
    items = root.findall('./channel/item')
    if not items:
        raise ValueError('RIA RSS has no channel items')
    added = candidates = openings = attempts = deferred = 0
    failed = []
    for item in items:
        url = web_url(item.findtext('link'), 'ria.ru', subdomains=True)
        title = item.findtext('title')
        if not url or not title:
            continue
        possible_opening = bool(OPENING_WORDS.search(title) and LOCATION_WORDS.search(title))
        relevant = possible_opening or bool(BUSINESS_NEWS.search(title + ' ' + (item.findtext('description') or '')))
        candidates += int(relevant)
        openings += int(possible_opening)
        article, original = None, {}
        key = url if len(url) <= 250 else digest(url)
        if relevant and settings.source_ria_article_text:
            prior = db.scalar(select(SourceRecord).where(
                SourceRecord.source_id == 'ria', SourceRecord.external_id == key,
            ).order_by(SourceRecord.revision.desc()).limit(1))
            if prior and prior.facts.get('text_available') and prior.facts.get('headline') == title:
                continue
            if attempts < settings.source_ria_article_limit:
                attempts += 1
                try:
                    article, html = article_text(client, url)
                    original = save_original(settings.source_data_dir, '.html', html)
                except (httpx.HTTPError, ValueError):
                    failed.append(url)
            else:
                deferred += 1
            if prior and prior.document_id and not article:
                continue
        published = item.findtext('pubDate')
        try:
            published_at = parsedate_to_datetime(published) if published else None
        except ValueError:
            published_at = None
        if published_at and published_at.tzinfo is None:
            published_at = None
        raw = {'guid': item.findtext('guid'), 'link': url, 'category': item.findtext('category'), 'pubDate': published}
        next_record = Incoming(
            external_id=key,
            kind='news_candidate' if relevant else 'news_link',
            title=title, text=article or title, source_url=url, fetch_url=RIA_RSS, mime_type='text/html' if article else 'application/rss+xml',
            facts={'headline': title, 'opening_keyword_match': possible_opening, 'business_keyword_match': relevant,
                   'text_available': article is not None,
                   'publisher': 'РИА Новости'}, raw={**raw, **original, 'title': title},
            published_at=published_at, queue_for_llm=article is not None,
        )
        added += save_record(db, 'ria', next_record, initial_snapshot)
    return {'feed': RIA_RSS}, {'items': len(items), 'new_records': added, 'opening_candidates': openings,
                               'business_candidates': candidates, 'pages_complete': not deferred,
                               'deferred_articles': deferred,
                               'article_text_enabled': settings.source_ria_article_text,
                               'failed_articles': failed, 'usage_terms': RIA_RULES}


class Notice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    notice_id: str = Field(min_length=1, max_length=100)
    notice_date: date
    location_name: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=150)
    address: str = Field(min_length=1, max_length=300)
    applicant_inn: str = Field(min_length=10, max_length=12)
    applicant_name: str = Field(min_length=1, max_length=250)
    ogrn: str | None = Field(default=None, pattern=r'^[0-9]{13}([0-9]{2})?$')
    okved: str | None = Field(default=None, pattern=r'^[0-9]{2}(\.[0-9]{1,2}){0,2}$')


def address_key(city, address):
    normalized = unicodedata_text(address)
    normalized = re.sub(r'\b(пр[. -]*т|просп[.]?)\s+', 'проспект ', normalized)
    normalized = re.sub(r'(?<![а-яa-z])(стр[.]?|с)\s*(?=\d)', ' строение ', normalized)
    normalized = re.sub(r'\bд[.]?\s*(?=\d)', '', normalized)
    return name_key(city + ' ' + normalized)


def unicodedata_text(value):
    return unicodedata.normalize('NFKC', value).casefold().replace('ё', 'е')


def manual_notice(notice):
    if not valid_inn(notice.applicant_inn):
        raise ValueError('Invalid INN in ERVK notice')
    facts = {**notice.model_dump(mode='json'), 'address_key': address_key(notice.city, notice.address),
             'acquisition': 'manual_lookup', 'opening_date': None}
    return Incoming(
        external_id=notice.notice_id, kind='business_activity_notice', title=notice.location_name,
        text=f'Уведомление {notice.notice_id} от {notice.notice_date:%d.%m.%Y}. '
             f'{notice.location_name}, {notice.city}, {notice.address}. ИНН заявителя {notice.applicant_inn}.',
        source_url=ERVK, fetch_url=ERVK, mime_type='application/json', facts=facts, raw=notice.model_dump(mode='json'),
        inn=notice.applicant_inn, source_as_of=notice.notice_date,
    )
