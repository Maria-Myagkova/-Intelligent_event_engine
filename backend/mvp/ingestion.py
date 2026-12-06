
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event as ThreadEvent, Thread
from time import monotonic
from urllib.parse import urljoin
import json
import logging
import re

import httpx

from .company_check import check_company
from .domain import Company, Event, MSK, iso_day, signature
from .public_feeds import collect_naurr, public_directory, resolve_directory_company
from .public_telegram import configured_channels, source_name, sync_channel
from .sources import (
    BY_INN, MATERIALS, NEWS_SOURCES, PROGRAMS, RSS_SOURCES, TENDERS, article_record,
    annual_financial_events, annual_registry_events, cache_fns_archive, contract_events, date_in_text, debt_appearances, debt_changes, debt_elements,
    discover_articles, extract_debt, fns_releases, industry_news, live_profile, news_event, notice_events,
    read_support, rss_records, seed_companies, support_events,
)

LOGGER = logging.getLogger(__name__)
DIRECTORY_JOB = 'НАУРР · Реестр интеграторов и ФНС'
CASES_JOB = 'НАУРР · Кейсы роботизации'
DEBT_JOB = 'ФНС · Задолженность'
FINANCIAL_JOB = 'ФНС · Доходы и расходы'
HEADCOUNT_JOB = 'ФНС · Численность'
OFFENCES_JOB = 'ФНС · Налоговые правонарушения'
ARCHIVE_PAGES = {'ЦРБП': ('?page={}', 12), 'Роботизация 360': ('page/{}/', 12),
                 'Тесвел': ('?PAGEN_1={}', 4), 'Роботех': ('?PAGEN_1={}', 4)}

def choose_support(events):
    ordered = sorted(events, key=lambda e: (e.published, e.occurred or ""), reverse=True)
    financial = [event for event in ordered if event.kind == "grant_support"][:3]
    context = next((event for event in ordered if event.kind == "support_observed"), None)
    return financial + ([context] if context else [])


def release_metadata(url, matches, companies, archive):
    from zipfile import ZipFile
    points = {(iso_day(row['elements'][0]['attributes'].get('ДатаСост')),
               iso_day(row['elements'][0]['attributes'].get('ДатаДок'))) for row in matches}
    day, published = next(iter(points)) if len(points) == 1 else (None, None)
    with ZipFile(archive) as zipped:
        count = sum(item.filename.lower().endswith('.xml') for item in zipped.infolist())
    return {'source_url': url, 'source_as_of': day, 'published_at': published,
            'matches': matches, 'scanned_inns': sorted(companies), 'xml_files': count}

def add_seeds(store):
    companies = seed_companies()
    for company in companies.values():
        store.update_company(company, initial=True)
    current = store.companies()
    fixtures = json.loads((MATERIALS / "observations.json").read_text(encoding="utf8"))
    seed_events = []
    for row in fixtures["articles"]:
        if event := news_event(row, current):
            seed_events.append(event)
    seed_events.extend(
        Event(kind="telegram_news_review", stage="review", scope="market", **row)
        for row in fixtures["telegram_news"]
    )
    for row in fixtures["support"]:
        if row["inn"] in current:
            seed_events.extend(choose_support(support_events(row["records"], current[row["inn"]])))
    previous_release = None
    previous_debt = []
    for row in sorted(fixtures["debt"], key=lambda release: release.get("source_as_of", "")):
        records = list(debt_elements(row["matches"], current, row["source_url"]))
        seed_events.extend(records)
        if previous_release:
            seed_events.extend(debt_changes(previous_debt, records))
            seed_events.extend(debt_appearances(previous_release, row, records))
        previous_release, previous_debt = row, records
    seed_events.extend(contract_events(fixtures["procurement"], current))
    for event in seed_events:
        event.baseline = True
        store.add(event, notify=False)
    snapshot = MATERIALS / 'public_backfill.json'
    if snapshot.exists():
        saved = json.loads(snapshot.read_text(encoding='utf8'))
        for profile in saved['companies']:
            store.update_company(Company(**profile), initial=True)
        for row in saved['events']:
            if row['company']:
                row['company'] = Company(**row['company'])
            row['baseline'] = True
            store.add(Event(**row), notify=False)
        coverage = store.folder / 'fns-debt-coverage.json'
        if saved.get('fns_debt_releases') and not coverage.exists():
            coverage.write_text(json.dumps(saved['fns_debt_releases'], ensure_ascii=False), encoding='utf8')

class Collector:
    def __init__(self, store):
        self.store = store

    def run(self, name, fn):
        try:
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(18, read=45),
                              headers={"User-Agent": "PSB-Radar-Robotics-Pilot/1.0"},
                              limits=httpx.Limits(max_connections=6)) as http:
                count, detail, version = fn(http)
            self.store.set_source(name, "partial" if detail else "ok", count, detail, version)
            return True
        except Exception as exc:
            LOGGER.warning("%s: %s", name, exc)
            self.store.set_source(name, "error", detail=str(exc)[:360])
            return False

    def profiles(self, http):
        issues = []
        count = 0
        discovered = ({'inn': company.inn, 'name': company.name, 'aliases': company.aliases,
                       'identity_url': company.url, 'role': company.role}
                      for company in self.store.companies().values() if company.inn not in BY_INN)
        for seed in [*BY_INN.values(), *discovered]:
            try:
                self.store.update_company(live_profile(http, seed))
                count += 1
            except Exception as error:
                issues.append(f"{seed['name']}: {error!s}"[:145])
        if not count:
            raise ValueError("; ".join(issues)[:360])
        return count, "; ".join(issues)[:360] or None, None

    def industry_registry(self, http):
        entries = public_directory(http)
        failures = 0
        matched = 0
        for entry in entries:
            try:
                company = resolve_directory_company(http, entry)
                if company:
                    if company.inn not in BY_INN:
                        self.store.update_company(company)
                    matched += 1
            except (ValueError, KeyError, httpx.HTTPError):
                failures += 1
        if not matched:
            raise ValueError('Не удалось подтвердить ни одного участника отраслевого реестра по ФНС')
        return matched, f'Ошибки поиска в ФНС: {failures}.' if failures else None, signature(entries)

    def industry_cases(self, http):
        roster = self.store.companies()
        version = signature(sorted((key, company.aliases) for key, company in roster.items()))
        return collect_naurr(http, self.store, backfill=self.store.source(CASES_JOB).get('version') != version, version=version)

    def support(self, http):
        count, success, failures = 0, 0, []
        for company in self.store.companies().values():
            if not company.active:
                continue
            try:
                events = read_support(http, company)
                success += 1
                for event in choose_support(events):
                    count += self.store.add(event)
            except Exception as exc:
                failures.append(f"{company.name}: {exc!s}"[:145])
        if not success and failures:
            raise ValueError("; ".join(failures)[:360])
        return count, "; ".join(failures)[:360] or None, None

    def debt(self, http):
        urls = fns_releases(http, 'debtam')[:2]
        companies = self.store.companies()
        version = signature([urls, sorted(companies)])
        state = self.store.source(DEBT_JOB)
        if state.get('version') == version:
            return 0, None, version
        count = 0
        previous, previous_events = None, []
        releases = []
        for url in reversed(urls):
            archive = cache_fns_archive(http, url, self.store.folder, 'debt')
            matches = extract_debt(archive, companies)
            current = release_metadata(url, matches, companies, archive)
            releases.append({key: value for key, value in current.items() if key != 'matches'} |
                            {'observed_inns': sorted({row['inn'] for row in matches})})
            events = list(debt_elements(matches, companies, url))
            comparisons = list(debt_changes(previous_events, events))
            if previous:
                comparisons.extend(debt_appearances(previous, current, events))
            compared_inns = {event.company.inn for event in comparisons}
            notify = bool(state.get('last_success') and url == urls[0])
            count += sum(self.store.add(event, notify=notify and event.company.inn not in compared_inns) for event in events)
            count += sum(self.store.add(event, notify=notify) for event in comparisons)
            previous, previous_events = current, events
        path = self.store.folder / 'fns-debt-coverage.json'
        previous_releases = json.loads(path.read_text(encoding='utf8')) if path.exists() else []
        history = {entry['source_url']: entry for entry in previous_releases + releases}
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(list(history.values()), ensure_ascii=False), encoding='utf8')
        temporary.replace(path)
        return count, None, version

    def financial(self, http):
        url = fns_releases(http, 'revexp')[0]
        companies = self.store.companies()
        version = signature([url, sorted(companies)])
        if self.store.source(FINANCIAL_JOB).get('version') == version:
            return 0, None, version
        count = sum(self.store.add(event, notify=False) for event in annual_financial_events(http, companies, url, self.store.folder))
        return count, None, version

    def annual_registry(self, http, name, dataset):
        url = fns_releases(http, dataset)[0]
        companies = self.store.companies()
        version = signature([url, sorted(companies)])
        if self.store.source(name).get('version') == version:
            return 0, None, version
        count = sum(self.store.add(event, notify=False) for event in annual_registry_events(http, companies, url, self.store.folder, dataset))
        return count, None, version

    def _read_article(self, http, name, url, companies, *, notify=True):
        if self.store.has_event("news:" + signature(url.rstrip("/"))[:24]):
            return False
        data = article_record(http, name, url)
        if not data:
            return False
        if event := news_event(data, companies) or industry_news(data):
            earliest = (datetime.now(MSK).date() - timedelta(days=180)).isoformat()
            if event.published >= earliest:
                return self.store.add(event, notify=notify)
        return False

    def news(self, http, name, url, prefix):
        companies = self.store.companies()
        links = dict(discover_articles(http, url, prefix))
        count, errors = 0, []
        backfill = name in ARCHIVE_PAGES and self.store.source(f'Новости · {name}').get('version') is None
        if backfill:
            page_url, total = ARCHIVE_PAGES[name]
            for page in range(2, total + 1):
                try:
                    links.update(discover_articles(http, urljoin(url, page_url.format(page)), prefix))
                except (httpx.HTTPError, ValueError) as error:
                    errors.append(str(error)[:130])
                    break
        for link in list(links)[:140 if backfill else 18]:
            if link.rstrip("/") in {url.rstrip("/") for url in PROGRAMS}:
                continue
            try:
                count += self._read_article(http, name, link, companies, notify=not backfill)
            except Exception as exc:
                errors.append(str(exc)[:130])
        return count, f"Ошибки чтения отдельных публикаций ({len(errors)}): {errors[0]}" if errors else None, 'archive-v1' if backfill else None

    def rss(self, http, name, url):
        companies = self.store.companies()
        count = 0
        for record in rss_records(http, name, url):
            if event := news_event(record, companies) or industry_news(record):
                count += self.store.add(event)
        return count, None, None

    def procurements(self, http):
        companies = self.store.companies()
        today = datetime.now(MSK).date()
        lookback = (today - timedelta(days=120)).isoformat()
        count, success, failures = 0, 0, []
        coverage = False
        for term in ("роботизированный комплекс", "роботизированная ячейка", "промышленный робот", "робот", "паллетайзер"):
            for law in ("44", "223"):
                try:
                    params = {"query": term, "law": law, "state": "all", "published_from": lookback, "limit": "100"}
                    for _ in range(2):
                        response = http.get(TENDERS, params=params)
                        response.raise_for_status()
                        data = response.json()
                        coverage |= data.get("market_complete") is not True
                        for event in contract_events(data, companies):
                            count += self.store.add(event)
                        for event in notice_events(data):
                            count += self.store.add(event, notify=False)
                        if not data.get("next_cursor"):
                            break
                        params["cursor"] = data["next_cursor"]
                    success += 1
                except Exception as exc:
                    failures.append(str(exc)[:120])
        if not success:
            raise ValueError(failures[0] if failures else "Нет ответа")
        notes = ["Частичный охват рынка. Поставщик и дата берутся из записи контракта."] if coverage else []
        if failures:
            notes.append(f"Ошибок запросов: {len(failures)}.")
        return count, " ".join(notes) or None, None

    def programs(self, http):
        count = 0
        for url in PROGRAMS:
            record = article_record(http, "ЦРБП · Меры поддержки", url)
            if not record:
                raise ValueError("Не удалось прочитать карточку меры поддержки")
            deadline = re.search(r"подать заявку можно до ([^.]+)", record["body"], re.I)
            end = date_in_text(deadline[1]) if deadline else None
            if not end:
                raise ValueError("В карточке не найден срок подачи заявок")
            start = record["published"]
            today = datetime.now(MSK).date().isoformat()
            active = start <= today <= end
            title = record["title"][:235]
            event = Event(
                "program:" + signature(url)[:20], "support_program", title,
                f"Приём заявок на компенсацию затрат до {datetime.fromisoformat(end):%d.%m.%Y}.", "ЦРБП · Меры поддержки", url, start,
                scope="market", facts={"Приём заявок до": end, "Статус": "Приём открыт" if active else "Вне периода приёма"},
                notes=["Эта мера адресована покупателям из обрабатывающей промышленности. Она хранится как отраслевой контекст для наблюдаемых поставщиков."],
            )
            count += self.store.add(event)
        return count, None, None

    def jobs(self):
        from functools import partial
        return {
            DIRECTORY_JOB: (86400, self.industry_registry),
            CASES_JOB: (1800, self.industry_cases),
            "ФНС · Реестр МСП": (86400, self.profiles),
            "ФНС · Получатели поддержки": (14400, self.support),
            DEBT_JOB: (21600, self.debt),
            FINANCIAL_JOB: (21600, self.financial),
            HEADCOUNT_JOB: (86400, partial(self.annual_registry, name=HEADCOUNT_JOB, dataset='sshr2019')),
            OFFENCES_JOB: (86400, partial(self.annual_registry, name=OFFENCES_JOB, dataset='taxoffence')),
            "СпросРадар · Закупки": (3600, self.procurements),
            "ЦРБП · Программы": (21600, self.programs),
            **{source_name(channel): (300, partial(sync_channel, store=self.store, channel=channel))
               for channel in configured_channels()},
            **{f"Новости · {name}": (1800, partial(self.news, name=name, url=url, prefix=prefix))
               for name, url, prefix in NEWS_SOURCES},
            **{f"RSS · {name}": (1800, partial(self.rss, name=name, url=url)) for name, url in RSS_SOURCES},
        }

class Scheduler:
    def __init__(self, collector, interval_override=0):
        self.collector = collector
        self.jobs = collector.jobs()
        self.interval_override = interval_override
        self.stop = ThreadEvent()
        self.wake = ThreadEvent()
        self.manual = ThreadEvent()
        self.thread = Thread(target=self.loop, name="radar-ingestion", daemon=True)

    def start(self):
        self.thread.start()

    def refresh(self):
        if not self.thread.is_alive():
            return False
        self.manual.set()
        self.wake.set()
        return True

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)

    def loop(self):
        pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="radar-source")
        debt_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="radar-archives")
        company_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="radar-company")
        company_task = None
        due = dict.fromkeys(self.jobs, 0.0)
        pending = {}
        try:
            while not self.stop.is_set():
                if company_task is None or company_task.done():
                    if job := self.collector.store.claim_company_check():
                        company_task = company_pool.submit(self.run_company_check, job)
                manual = self.manual.is_set()
                self.manual.clear()
                for name, (interval, fn) in self.jobs.items():
                    task = pending.get(name)
                    clock = monotonic()
                    if task and not task.done():
                        continue
                    if task:
                        del pending[name]
                        delay = self.interval_override or interval
                        # A transient outage should not defer the next attempt for hours.
                        if task.exception() is not None or not task.result():
                            delay = min(delay, 300)
                        due[name] = clock + delay
                    if manual or due[name] <= clock:
                        executor = debt_pool if name in {DEBT_JOB, FINANCIAL_JOB, HEADCOUNT_JOB, OFFENCES_JOB} else pool
                        pending[name] = executor.submit(self.collector.run, name, fn)
                self.wake.wait(1)
                self.wake.clear()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            debt_pool.shutdown(wait=False, cancel_futures=True)
            company_pool.shutdown(wait=False, cancel_futures=True)

    def run_company_check(self, job):
        try:
            status, report = check_company(self.collector.store, job)
        except Exception as error:
            LOGGER.error('Company check failed for %s (%s)', job['inn'], type(error).__name__)
            status, report = 'error', {'message': 'Проверка прервалась. Её можно повторить из карточки.'}
        self.collector.store.finish_company_check(job, status, report)
