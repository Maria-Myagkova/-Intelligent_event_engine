"""Public industry directories and event feeds used by the radar."""
from concurrent.futures import ThreadPoolExecutor
import csv
from io import StringIO
import re
from urllib.parse import urljoin, urlsplit

import httpx
from lxml import html

from backend.app.domain.models import Event, iso_day, signature
from backend.app.integrations.sources import FNS_MSP, clean, parse_profile, related_companies

DIRECTORY = "https://registries.habr.com/robot-integrators/"
NAURR_CASES = "https://robotunion.ru/projects/robotizationcases"
TILDA = "https://feeds.tildaapi.com/api/"

LEGAL = re.compile(r'^\s*(?:ООО|АО|ПАО|НАО|АНО|ЗАО|ОАО)\s+|^общество с ограниченной ответственностью\s+|^(?:публичное\s+)?акционерное общество\s+', re.I)
REGIONS = {'г. Москва': '77', 'г. Санкт-Петербург': '78', 'Московская область': '50',
           'Челябинская область': '74', 'Республика Татарстан': '16', 'Свердловская область': '66',
           'Самарская область': '63', 'Калининградская область': '39', 'Томская область': '70',
           'Новосибирская область': '54', 'Пермский край': '59', 'Республика Башкортостан': '02',
           'Нижегородская область': '52', 'Калужская область': '40', 'Приморский край': '25',
           'Курская область': '46', 'Тульская область': '71', 'Республика Коми': '11',
           'Владимирская область': '33', 'Рязанская область': '62', 'Пензенская область': '58',
           'Вологодская область': '35', 'Липецкая область': '48', 'Ростовская область': '61',
           'Саратовская область': '64', 'Удмуртская Республика': '18', 'Ленинградская область': '47',
           'Брянская область': '32'}


def legal_name(value):
    return clean(re.sub(r'[^\w]+', ' ', LEGAL.sub('', value.casefold()).replace('ё', 'е')))


def public_directory(http):
    response = http.get(DIRECTORY)
    response.raise_for_status()
    tree = html.fromstring(response.content)
    for source in tree.xpath('//script[@type="module"]/@src'):
        url = urljoin(DIRECTORY, source)
        if urlsplit(url).hostname != urlsplit(DIRECTORY).hostname:
            continue
        asset = http.get(url)
        asset.raise_for_status()
        found = re.search(r'`\ufeff?(id,name,region,is_manufacturer,[^`]+)`', asset.text)
        if found:
            rows = list(csv.DictReader(StringIO(found[1])))
            if len(rows) >= 20 and all(row.get('name') for row in rows):
                return rows
    raise ValueError('В реестре НАУРР и Хабра не найден опубликованный список организаций')


def resolve_directory_company(http, entry):
    label = entry['name']
    if not LEGAL.match(label):
        return None
    name = re.sub(r'\s*\([A-Za-z0-9 ._-]+\)\s*$', '', label)
    alias = clean(LEGAL.sub('', name)).strip('«»" ')
    if len(alias) < 4:
        return None
    response = http.get(FNS_MSP, params={'query': alias, 'mode': 'quick'})
    response.raise_for_status()
    data = response.json()
    rows = data.get('data', [])
    if data.get('rowCount') != len(rows):
        return None
    region = REGIONS.get(entry.get('region'))
    matches = [row for row in rows if legal_name(row.get('name_ex', '')) == legal_name(name)
               and (not region or row.get('regioncode') == region)]
    if len(matches) != 1:
        return None
    row = matches[0]
    inn = row.get('inn', '')
    if not (len(inn) == 10 and inn.isdigit() and row.get('is_active') == 1):
        return None
    brand = clean(entry.get('company_alias'))
    aliases = [alias]
    if re.fullmatch(r'[a-zA-Z][a-zA-Z0-9-]{4,35}', brand) and brand.casefold() != alias.casefold():
        aliases.append(brand)
    return parse_profile({'inn': inn, 'name': label, 'aliases': aliases, 'identity_url': DIRECTORY,
                          'role': 'Интегратор из отраслевого реестра НАУРР и Хабра'},
                         row, iso_day(data.get('dtQueryEnd')))


def naurr_feed_settings(http):
    response = http.get(NAURR_CASES)
    response.raise_for_status()
    entries = re.findall(r"feeduid\s*:\s*'(\d+)'(?:(?!feeduid).){0,1600}?t_feed_init\('(\d+)'", response.text, re.S)
    if not entries:
        raise ValueError('Не найдены настройки лент кейсов НАУРР')
    return entries


def naurr_article(http, summary):
    url = summary.get('url', '')
    if urlsplit(url).hostname != 'robotunion.ru' or '/tpost/' not in url:
        return None
    response = http.get(TILDA + 'getpost/', params={'postuid': summary['uid']})
    response.raise_for_status()
    post = response.json()['post']
    if post.get('uid') != summary['uid']:
        raise ValueError('Лента вернула другой идентификатор кейса')
    title = clean(post.get('title') or summary.get('title'))
    day = iso_day(summary.get('published')) or iso_day(summary.get('date'))
    raw = post.get('text') or post.get('descr') or ''
    tree = html.fragment_fromstring(raw, create_parent=True)
    sections = [clean(item.text_content()) for item in tree.xpath('//*[contains(@class,"t-redactor__text")]')]
    body = clean(' '.join(sections)) or clean(tree.text_content())
    if not title or not day or len(body) < 100:
        return None
    return {'source': 'НАУРР · Кейсы роботизации', 'url': url, 'title': title,
            'published': day, 'body': body, 'sections': sections}


def naurr_case(http, summary, companies):
    record = naurr_article(http, summary)
    if not record:
        return None
    title, body, day, url = (record[key] for key in ('title', 'body', 'published', 'url'))
    matches = related_companies(title, companies)
    company = matches[0] if len(matches) == 1 else None
    evidence = next((part for part in record['sections'] if re.search(r'внедр|запущ|результат|реализован', part, re.I)), body)
    facts = {'Категория кейса': summary.get('parts') or None}
    pilot_confirmed = bool(re.search(r'пилот\w*.{0,90}(?:принят|успешно заверш[её]н|переш[её]л.{0,20}тиражир)', body, re.I))
    return Event('naurr:' + summary['uid'], 'pilot_completed' if pilot_confirmed else 'deployment', title,
                 'НАУРР опубликовала кейс промышленной роботизации. Подробности проекта доступны в источнике.',
                 'НАУРР · Кейсы роботизации', url, day, stage='fact' if company else 'context', company=company,
                 scope='company' if company else 'market', facts=facts,
                 evidence=[{'quote': evidence[:245], 'url': url}],
                 notes=['Указана дата публикации кейса. Дату внедрения и текущую потребность сверяйте отдельно.'],
                 method='Официальная карточка отраслевого кейса')


def collect_naurr(http, store, *, backfill, version):
    records = {}
    for feed, block in naurr_feed_settings(http):
        cursor = 1
        for _ in range(7 if backfill else 1):
            response = http.get(TILDA + 'getfeed/', params={'feeduid': feed, 'recid': block, 'slice': cursor, 'size': 25})
            response.raise_for_status()
            payload = response.json()
            records.update((item['uid'], item) for item in payload['posts'])
            cursor = payload.get('nextslice')
            if not cursor:
                break
    pending = list(records.values()) if backfill else [item for uid, item in records.items() if not store.has_event('naurr:' + uid)]
    companies = store.companies()
    count, failures, skipped = 0, 0, 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(naurr_case, http, item, companies) for item in pending]
        for task in tasks:
            try:
                event = task.result()
                if event:
                    count += store.add(event, notify=not backfill)
                else:
                    skipped += 1
            except (ValueError, KeyError, httpx.HTTPError):
                failures += 1
    if pending and len(pending) == failures:
        raise ValueError('Не удалось получить подробности кейсов НАУРР')
    detail = f'Ошибки чтения: {failures}, пропущено неполных карточек: {skipped}.' if failures else None
    return count, detail, None if failures else version
