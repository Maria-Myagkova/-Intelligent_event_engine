"""Read public identity evidence, with a daily cache and exact matching."""
import re
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from ..documents import HTMLText, normalize
from ..models import SourceRecord
from ..verification import valid_inn
from .feeds import page_bytes, web_url
from .repository import Incoming, name_key, resolution, save_record
from .egrul import EGRUL, lookup_egrul

SME_SEARCH = 'https://rmsp.nalog.ru/search.html'
SME_QUERY = 'https://rmsp.nalog.ru/search-proc.json'
LEGAL_NAME = re.compile(r'\b(?:ООО|ПАО|АО|НАО|ОАО|ЗАО)\s+[«"]([^»"\n]+)[»"]', re.IGNORECASE)
FORMS = re.compile(r'^(?:общество с ограниченной ответственностью|публичное акционерное общество|'
                   r'индивидуальный предприниматель|акционерное общество|ооо|пао|оао|нао|зао|ао|ип)\s+', re.IGNORECASE)
CATEGORIES = {1: 'micro', 2: 'small', 3: 'medium'}


def entity_key(name):
    return FORMS.sub('', name_key(name)) if name else ''


def brand_key(name):
    return name_key(name).replace(' ', '')


def legal_ogrn(number):
    if not re.fullmatch(r'[1-9](?:[0-9]{12}|[0-9]{14})', number):
        return False
    divisor = 11 if len(number) == 13 else 13
    return int(number[:-1]) % divisor % 10 == int(number[-1])


def recent_record(db, source, key):
    return db.scalar(select(SourceRecord).where(
        SourceRecord.source_id == source, SourceRecord.external_id == key,
    ).order_by(SourceRecord.revision.desc()).limit(1))


def requisites_page(markup, host):
    parser = HTMLText()
    parser.feed(markup)
    parser.close()
    text = normalize(''.join(parser.parts))
    table = re.split(r'реквизиты компании', text, flags=re.IGNORECASE)[-1]
    label = re.search(r'\bНаименование\s+((?:ООО|АО|ПАО)\s+[«"][^»"\n]+[»"])', table, re.I)
    inn = re.search(r'\bИНН\s*:?\s*(\d{10})(?!\d)', table)
    ogrn = re.search(r'\bОГРН\s*:?\s*(\d{13})(?!\d)', table)
    if not label or not inn or not ogrn or not valid_inn(inn[1]) or not legal_ogrn(ogrn[1]):
        raise ValueError('The publisher did not expose a single set of valid legal requisites')
    if any(len(set(re.findall(pattern, table))) != 1 for pattern in (
        r'\bИНН\s*:?\s*(\d{10})(?!\d)', r'\bОГРН\s*:?\s*(\d{13})(?!\d)',
    )):
        raise ValueError('More than one legal entity is listed on the publisher page')
    return {'legal_name': label[1], 'inn': inn[1], 'ogrn': ogrn[1],
            'brand': brand_key(host.removeprefix('www.').split('.')[0]),
            'quote': f'{label[1]} · ИНН {inn[1]} · ОГРН {ogrn[1]}'}


def get_requisites(db, client, url, now):
    host = urlsplit(url).hostname
    if not host or not web_url(url, host):
        return None
    cached = recent_record(db, 'company_requisites', url)
    if cached and now - cached.observed_at < timedelta(days=1):
        return cached.facts
    markup, _ = page_bytes(client, url, host)
    facts = {**requisites_page(markup, host), 'url': url, 'checked_at': now.isoformat()}
    save_record(db, 'company_requisites', Incoming(
        external_id=url, kind='company_requisites', title=facts['legal_name'],
        text=facts['quote'], source_url=url, fetch_url=url, mime_type='text/html',
        inn=facts['inn'], facts=facts, raw={},
    ), initial_snapshot=False)
    return facts


def registry_lookup(db, client, inn, ogrn, now):
    """Search the official public form only by an exact, checksum-verified INN."""
    local = resolution(db, inn=inn, ogrn=ogrn)
    if local['status'] == 'resolved' and now.date() - local['registry_as_of'] <= timedelta(days=45):
        return {**local, 'date': str(local['registry_as_of']), 'registry_as_of': str(local['registry_as_of']),
                'company': {**local['company'], 'included_on': str(local['company']['included_on'] or '')}}
    key = f'{inn}:{ogrn or ""}'
    cached = recent_record(db, 'sme_lookup', key)
    if cached and now - cached.observed_at < timedelta(days=1):
        return cached.facts
    response = client.get(SME_QUERY, params={'query': inn, 'page': 1}, follow_redirects=False)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload.get('data'), list):
        raise ValueError('Unexpected response from public SME search')
    rows = [row for row in payload['data'] if row.get('inn') == inn]
    if len(rows) > 1:
        raise ValueError('Conflicting rows from public SME search')
    result = {'status': 'unresolved', 'reason': 'not_found_in_public_search',
              'date': now.date().isoformat(), 'scope': 'public_search', 'company': None}
    if rows:
        item = rows[0]
        if ogrn and item.get('ogrn') != ogrn:
            result['reason'] = 'ogrn_conflict'
        elif item.get('is_active') != 1 or item.get('category') not in CATEGORIES:
            result['reason'] = 'inactive_or_unknown_category'
        elif not legal_ogrn(item.get('ogrn') or '') or not item.get('name_ex'):
            result['reason'] = 'incomplete_registry_record'
        else:
            result.update(status='resolved', reason='exact_inn_public_sme', company={
                'inn': inn, 'ogrn': item['ogrn'], 'name': item['name_ex'],
                'category': CATEGORIES[item['category']], 'region_code': item.get('regioncode'),
                'city': item.get('cityname'), 'okved_main': item.get('okved1'),
                'okved_name': item.get('okved1name'), 'included_on': (item.get('dtregistry') or '').split(' ')[0],
                'source': {'url': f'{SME_SEARCH}?query={inn}'},
            })
    save_record(db, 'sme_lookup', Incoming(
        external_id=key, kind='sme_lookup', title='Проверка ИНН в реестре МСП',
        text=f'Реестр МСП, запрос по ИНН {inn}', source_url=f'{SME_SEARCH}?query={inn}',
        fetch_url=str(response.url), mime_type='application/json', inn=inn,
        facts={**result, 'checked_at': now.isoformat()}, raw={},
    ), initial_snapshot=False)
    return result


def identify(db, client, event, doc, sites, now, cached_sites):
    """An INN in a model answer is a lead; bind it to the documented subject."""
    if event.facts.get('subject_role') in {'industry', 'program'} or event.event_type in {'support_program', 'industry_change'}:
        return {'status': 'not_applicable', 'evidence': []}
    subject = entity_key(event.company_name)
    inn, ogrn, evidence = None, None, []
    if event.inn and valid_inn(event.inn):
        inn = event.inn
        fact = event.facts.get('inn')
        if fact:
            evidence.append({'kind': 'document_inn', 'url': doc.source_url, 'quote': fact['quote']})
    for url in sites:
        domain_brand = brand_key((urlsplit(url).hostname or '').removeprefix('www.').split('.')[0])
        if not domain_brand or brand_key(event.company_name) != domain_brand:
            continue
        if url not in cached_sites:
            cached_sites[url] = get_requisites(db, client, url, now)
        content = cached_sites[url]
        if not content:
            continue
        names = [match for match in LEGAL_NAME.finditer(doc.text)
                 if entity_key(match[0]) == entity_key(content['legal_name'])]
        if not names:
            continue
        if inn and inn != content['inn']:
            return {'status': 'ambiguous', 'reason': 'conflicting_inns', 'evidence': evidence}
        inn, ogrn = content['inn'], content['ogrn']
        evidence += [
            {'kind': 'publisher_name', 'url': doc.source_url, 'quote': names[0][0]},
            {'kind': 'official_requisites', 'url': url, 'quote': content['quote']},
        ]
        break
    if not inn:
        # Keep namesakes as candidates. Additional public requisites are required for auto-linking.
        queries = list(dict.fromkeys(m[0] for m in LEGAL_NAME.finditer(doc.text)
                                    if entity_key(m[0]) == subject))
        if queries:
            try:
                result = lookup_egrul(db, client, queries[0], now)
                candidates = [row for row in result['candidates']
                              if entity_key(row.get('n')) == subject or entity_key(row.get('c')) == subject]
                proposed = [{'inn': row['i'], 'ogrn': row['o'], 'name': row['n'],
                             'region': row['rn'], 'url': EGRUL} for row in candidates
                            if row.get('i') and valid_inn(row['i'])]
                return {'status': 'ambiguous' if len(proposed) > 1 else 'unresolved',
                        'reason': 'name_candidates_need_corroboration' if proposed else result.get('reason', 'no_corroborated_inn'),
                        'candidates': proposed, 'evidence': evidence}
            except (httpx.HTTPError, ValueError):
                return {'status': 'unresolved', 'reason': 'registry_lookup_unavailable', 'evidence': evidence}
        return {'status': 'unresolved', 'reason': 'no_corroborated_inn', 'evidence': evidence}
    try:
        registration = lookup_egrul(db, client, inn, now)
    except (httpx.HTTPError, ValueError):
        registration = {'status': 'unavailable', 'candidates': []}
    matches = [row for row in registration['candidates'] if row.get('i') == inn]
    if len(matches) == 1:
        row = matches[0]
        if ogrn and row.get('o') != ogrn:
            return {'status': 'ambiguous', 'reason': 'conflicting_ogrn', 'evidence': evidence}
        if ogrn or subject in {entity_key(row.get('n')), entity_key(row.get('c'))}:
            ogrn = row.get('o')
            evidence.append({'kind': 'egrul', 'url': EGRUL,
                             'quote': f"{row.get('n')} · ИНН {inn} · ОГРН {ogrn}"})
    try:
        registry = registry_lookup(db, client, inn, ogrn, now)
    except (httpx.HTTPError, ValueError):
        registry = {'status': 'unresolved', 'reason': 'registry_lookup_unavailable', 'company': None}
    company = registry.get('company') or {}
    if registry['reason'] == 'ogrn_conflict':
        return {'status': 'ambiguous', 'reason': 'conflicting_ogrn', 'evidence': evidence}
    # For an INN from text, independently check the legal name (or the official-site OGRN).
    if not ogrn and (not company or subject != entity_key(company.get('name'))):
        return {'status': 'unresolved', 'reason': 'subject_inn_not_confirmed',
                'proposed_inn': inn, 'evidence': evidence}
    if company:
        evidence.append({'kind': 'sme_registry', 'url': company['source']['url'],
                         'quote': f"{company['name']} · ИНН {inn}"})
    return {'status': 'verified' if company else 'identified',
            'reason': registry['reason'], 'inn': inn, 'ogrn': ogrn or company.get('ogrn'),
            'company': company or None, 'registry': registry, 'evidence': evidence}
