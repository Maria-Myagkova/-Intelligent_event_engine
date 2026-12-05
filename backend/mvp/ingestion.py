
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event as ThreadEvent, Thread
from time import monotonic
import json
import logging
import re

import httpx

from .domain import Event, MSK, iso_day, signature
from .sources import (
    BY_INN, MATERIALS, NEWS_SOURCES, PROGRAMS, RSS_SOURCES, TENDERS, article_record,
    contract_events, date_in_text, debt_appearances, debt_changes, debt_elements, debt_release, discover_articles, live_profile, news_event,
    read_debt, read_support, rss_records, seed_companies, support_events,
)

LOGGER = logging.getLogger(__name__)

def choose_support(events):
    ordered = sorted(events, key=lambda e: (e.published, e.occurred or ""), reverse=True)
    financial = [event for event in ordered if event.kind == "grant_support"][:3]
    context = next((event for event in ordered if event.kind == "support_observed"), None)
    return financial + ([context] if context else [])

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
        for seed in BY_INN.values():
            try:
                self.store.update_company(live_profile(http, seed))
                count += 1
            except Exception as error:
                issues.append(f"{seed['name']}: {error!s}"[:145])
        if not count:
            raise ValueError("; ".join(issues)[:360])
        return count, "; ".join(issues)[:360] or None, None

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
        url = debt_release(http)
        previous_url = self.store.source("ФНС · Задолженность").get("version")
        if previous_url == url:
            return 0, None, url
        records = read_debt(http, self.store.companies(), url, self.store.folder)
        if previous_url:
            previous = read_debt(http, self.store.companies(), previous_url, self.store.folder)
        else:
            previous = []
        changes = list(debt_changes(previous, records))
        compared_inns = {event.company.inn for event in changes}
        observations = [self.store.add(e, notify=e.company.inn not in compared_inns) for e in records]
        return sum(observations) + sum(self.store.add(e) for e in changes), None, url

    def _read_article(self, http, name, url, companies):
        if self.store.has_event("news:" + signature(url.rstrip("/"))[:24]):
            return False
        data = article_record(http, name, url)
        if not data:
            return False
        if event := news_event(data, companies):
            earliest = (datetime.now(MSK).date() - timedelta(days=180)).isoformat()
            if event.published >= earliest:
                return self.store.add(event)
        return False

    def news(self, http, name, url, prefix):
        companies = self.store.companies()
        links = discover_articles(http, url, prefix)
        count, errors = 0, []
        # Bounded scan over first-page links, including pages whose headline does not identify the company.
        for link, title in links[:12]:
            if link.rstrip("/") in {url.rstrip("/") for url in PROGRAMS}:
                continue
            try:
                count += self._read_article(http, name, link, companies)
            except Exception as exc:
                errors.append(str(exc)[:130])
        return count, f"Ошибки чтения отдельных публикаций ({len(errors)}): {errors[0]}" if errors else None, None

    def rss(self, http, name, url):
        companies = self.store.companies()
        count = 0
        for record in rss_records(http, name, url):
            if event := news_event(record, companies):
                count += self.store.add(event)
        return count, None, None

    def procurements(self, http):
        companies = self.store.companies()
        today = datetime.now(MSK).date()
        lookback = (today - timedelta(days=120)).isoformat()
        count, success, failures = 0, 0, []
        coverage = False
        for term in ("роботизированный комплекс", "роботизированная ячейка", "промышленный робот"):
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
            "ФНС · Реестр МСП": (86400, self.profiles),
            "ФНС · Получатели поддержки": (14400, self.support),
            "ФНС · Задолженность": (21600, self.debt),
            "СпросРадар · Закупки": (3600, self.procurements),
            "ЦРБП · Программы": (21600, self.programs),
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
        due = dict.fromkeys(self.jobs, 0.0)
        pending = {}
        try:
            while not self.stop.is_set():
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
                        executor = debt_pool if name == "ФНС · Задолженность" else pool
                        pending[name] = executor.submit(self.collector.run, name, fn)
                self.wake.wait(1)
                self.wake.clear()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            debt_pool.shutdown(wait=False, cancel_futures=True)
