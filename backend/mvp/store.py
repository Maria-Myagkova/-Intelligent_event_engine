
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import re
import sqlite3

from .domain import Company, Event, MSK, now, signature, source_evidence, source_links
from .public_telegram import NEWS_KIND
from .rules import TRIGGER_BY_KIND, recommend, refine_with_history
from .sources import related_companies

SNAPSHOT_SERIES = {
    'tax_debt': 'tax_debt',
    'tax_debt_appeared': 'tax_debt',
    'tax_debt_change': 'tax_debt',
    'tax_debt_decreased': 'tax_debt',
    'financial_snapshot': 'financial_snapshot',
    'headcount_snapshot': 'headcount_snapshot',
}

def write_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)

def decode_event(payload):
    data = json.loads(payload)
    if data["company"]:
        data["company"] = Company(**data["company"])
    return Event(**data)

def visible_facts(data):
    return [{"label": k, "value": v} for k, v in data.items()
            if k[:1].isupper() and v is not None and v != ""]

def snapshot_day(item):
    return item.occurred or item.published


def snapshot_order(item):
    return snapshot_day(item), item.kind != 'tax_debt', item.published


def timeline(history, current=None):
    current_series = SNAPSHOT_SERIES.get(current.kind) if current else None
    latest = {}
    for item in history:
        series = SNAPSHOT_SERIES.get(item.kind)
        if not series:
            continue
        if series == current_series and snapshot_day(item) == snapshot_day(current):
            continue
        if series not in latest or snapshot_order(item) > snapshot_order(latest[series]):
            latest[series] = item

    selected = {item.key for item in latest.values()}
    distinct = [item for item in history if item.kind not in SNAPSHOT_SERIES or item.key in selected]
    return [
        {'id': item.key, 'title': item.title, 'type': item.kind,
         'stage': item.facts.get('claim_stage', item.stage), 'date': item.published, 'occurred': item.occurred,
         'source': item.source, 'url': source_links(item.url)['url'], 'role': item.facts.get('Роль'),
         'description': item.description, 'facts': visible_facts(item.facts),
         'excerpt': item.evidence[0]['quote'] if item.facts.get('text_finding') else None}
        for item in distinct[:20]
    ]


def card(event, observed, current, *, today=None, history=(), allow_products=True):
    if event.kind == NEWS_KIND and not event.company:
        matches = related_companies(event.title, current)
        if len(matches) == 1:
            facts = {**event.facts, "Связь с компанией": "Однозначное совпадение названия в заголовке"}
            event = replace(event, company=matches[0], scope="company", facts=facts)
    if event.company and event.company.inn in current:
        event = replace(event, company=current[event.company.inn])
    company = event.company
    action = refine_with_history(event, recommend(event, today=today, allow_products=allow_products), history)
    ready = bool(company and company.active and event.stage != "review")
    lane = "market" if event.scope == "market" else "ready" if ready else "review"
    reasons = list(event.notes)
    if company and not company.active:
        reasons.append("В актуальной проверке нет активной записи МСП.")
    identity = {"status": "verified" if ready else "review", "company": None, "evidence": []}
    facts = dict(event.facts)
    facts["Метод извлечения"] = event.method
    if company:
        facts["Отрасль"] = "Промышленная робототехника"
        facts["Роль компании"] = company.role
        identity["company"] = {
            "inn": company.inn, "name": company.name, "category": company.category,
            "okved_main": company.okved, "source": source_links(company.registry_url),
        }
        identity["evidence"] = [{"quote": "Профиль, реквизиты и роль компании", "url": company.url}]
        if company.source_as_of:
            identity["evidence"].append({"quote": f"Проверка реестра МСП от {company.source_as_of}",
                                         **source_links(company.registry_url)})
    return {
        "id": event.key, "lane": lane, "event_type": event.kind, "title": event.title,
        "subject": company.name if company else event.title, "inn": company.inn if company else None,
        "description": event.description, "modality": event.stage, "period": event.occurred,
        "observed_at": observed, "action": action, "initial_sample": event.baseline,
        "trigger_id": TRIGGER_BY_KIND.get(event.kind),
        "source": {"name": event.source, **source_links(event.url), "published_at": event.published,
                   "published_at_precision": "day",
                   "source_as_of": event.occurred if event.kind.startswith("tax_") else None},
        "display_facts": visible_facts(facts), "identity": identity, "review_reasons": reasons,
        "evidence": source_evidence(event.evidence),
    }

class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.path = folder / "radar.sqlite3"
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS companies (inn TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                  id TEXT PRIMARY KEY, published TEXT NOT NULL, observed TEXT NOT NULL,
                  changed TEXT NOT NULL, revision TEXT NOT NULL, body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_published ON events(published DESC);
                CREATE INDEX IF NOT EXISTS events_company ON events(json_extract(body, '$.company.inn'), published DESC);
                CREATE TABLE IF NOT EXISTS notifications (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL,
                  business_key TEXT NOT NULL UNIQUE, body TEXT NOT NULL,
                  created_at TEXT NOT NULL, read_at TEXT
                );
                CREATE TABLE IF NOT EXISTS sources (
                  id TEXT PRIMARY KEY, last_attempt TEXT, last_success TEXT, status TEXT NOT NULL,
                  records INTEGER, detail TEXT, version TEXT
                );
                CREATE TABLE IF NOT EXISTS company_checks (
                  inn TEXT PRIMARY KEY, event_id TEXT NOT NULL, status TEXT NOT NULL,
                  queued_at TEXT NOT NULL, started_at TEXT, checked_at TEXT, report TEXT
                );
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def companies(self):
        with self.connection() as db:
            return {r["inn"]: Company(**json.loads(r["body"])) for r in db.execute("SELECT * FROM companies")}

    def update_company(self, company, initial=False):
        command = "INSERT OR IGNORE" if initial else "INSERT OR REPLACE"
        with self.connection() as db:
            db.execute(f"{command} INTO companies VALUES (?,?)", (company.inn, write_json(asdict(company))))

    def source(self, name):
        with self.connection() as db:
            row = db.execute("SELECT * FROM sources WHERE id=?", (name,)).fetchone()
            return dict(row) if row else {}

    def set_source(self, name, status, records=None, detail=None, version=None):
        at = now()
        with self.connection() as db:
            db.execute("""
                INSERT INTO sources VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  last_attempt=excluded.last_attempt, last_success=coalesce(excluded.last_success,sources.last_success),
                  status=excluded.status, records=coalesce(excluded.records,sources.records),
                  detail=excluded.detail, version=coalesce(excluded.version,sources.version)
            """, (name, at, at if status != "error" else None, status, records, detail, version))

    def sources(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM sources ORDER BY id")]

    def events(self, lane=None, kind=None, signals=False, since=None, inn=None, *, today=None, exclude_news=False):
        today = today or datetime.now(MSK).date()
        current = self.companies()
        sql = "SELECT * FROM events"
        conditions, args = [], []
        if since:
            conditions.append("published >= ?")
            args.append(since)
        if inn:
            conditions.append("json_extract(body, '$.company.inn') = ?")
            args.append(inn)
        if kind:
            conditions.append("json_extract(body, '$.kind') = ?")
            args.append(kind)
        if exclude_news:
            conditions.append("json_extract(body, '$.kind') != ?")
            args.append(NEWS_KIND)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY published DESC, observed DESC, id ASC"
        with self.connection() as db:
            rows = db.execute(sql, args).fetchall()
            funding = {}
            for row in db.execute("""SELECT body FROM events WHERE json_extract(body, '$.facts.funding_received') = 1
                                     AND published BETWEEN ? AND ?""",
                                  ((today - timedelta(days=365)).isoformat(), today.isoformat())):
                item = decode_event(row['body'])
                if item.company:
                    funding.setdefault(item.company.inn, []).append(item)
        entries = [(decode_event(row['body']), row['observed']) for row in rows]
        cards = [
            card(item, observed, current, today=today,
                 history=funding.get(item.company.inn, ()) if item.company else ())
            for item, observed in entries
        ]
        return [item for item in cards if (not lane or item["lane"] == lane)
                and (not signals or item["action"])]

    def _company_history(self, db, inn):
        minimum = (datetime.now(MSK).date() - timedelta(days=365)).isoformat()
        rows = db.execute("""SELECT body FROM events WHERE json_extract(body, '$.company.inn') = ?
                             AND published >= ? ORDER BY published DESC, id""", (inn, minimum))
        return [decode_event(row['body']) for row in rows]

    def company_history(self, inn):
        with self.connection() as db:
            company = db.execute('SELECT body FROM companies WHERE inn=?', (inn,)).fetchone()
            if company is None or not json.loads(company['body'])['active']:
                return None
            return timeline(self._company_history(db, inn))

    def event(self, key):
        with self.connection() as db:
            row = db.execute("SELECT * FROM events WHERE id=?", (key,)).fetchone()
            if not row:
                return None
            event = decode_event(row['body'])
            if not event.company:
                return card(event, row['observed'], self.companies() if event.kind == NEWS_KIND else {})
            inn = event.company.inn
            history = self._company_history(db, inn)
            check = db.execute('SELECT * FROM company_checks WHERE inn=?', (inn,)).fetchone()
        history = [item for item in history if item.key != event.key]
        result = card(event, row['observed'], self.companies(), history=history)
        result['company_history'] = timeline(history, current=event)
        result['company_check'] = ({'status': check['status'], 'checked_at': check['checked_at'],
                                   'report': json.loads(check['report'] or '{}')} if check else {'status': 'idle'})
        return result

    def queue_company_check(self, inn, event_id, *, db=None, force=False):
        if db is None:
            with self.connection() as connection:
                connection.execute('BEGIN IMMEDIATE')
                return self.queue_company_check(inn, event_id, db=connection, force=force)
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat(timespec='seconds')
        return bool(db.execute("""
            INSERT INTO company_checks(inn,event_id,status,queued_at) VALUES (?,?,'queued',?)
            ON CONFLICT(inn) DO UPDATE SET event_id=excluded.event_id,status='queued',queued_at=excluded.queued_at
            WHERE company_checks.status NOT IN ('queued','running')
              AND (? OR company_checks.queued_at <= ?)
            """, (inn, event_id, now(), force, cutoff)).rowcount)

    def claim_company_check(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat(timespec='seconds')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("""SELECT inn,event_id FROM company_checks WHERE status='queued'
                                OR (status='running' AND started_at < ?) ORDER BY queued_at LIMIT 1""", (cutoff,)).fetchone()
            if not row:
                return None
            started = now()
            db.execute("UPDATE company_checks SET status='running',started_at=? WHERE inn=?", (started, row['inn']))
            return {**dict(row), 'started': started}

    def finish_company_check(self, job, status, report):
        with self.connection() as db:
            db.execute("""UPDATE company_checks SET status=?,checked_at=?,report=?
                          WHERE inn=? AND started_at=? AND status='running'""",
                       (status, now(), write_json(report), job['inn'], job['started']))

    def has_event(self, key):
        with self.connection() as db:
            return db.execute("SELECT 1 FROM events WHERE id=?", (key,)).fetchone() is not None

    def observations(self):
        with self.connection() as db:
            rows = db.execute('SELECT body, observed, changed FROM events ORDER BY published, id').fetchall()
        return [(decode_event(row['body']), row['observed'], row['changed']) for row in rows]

    def add(self, event, notify=True, *, replace_existing=True):
        if not event.url or not re.match(r"^\d{4}-\d{2}-\d{2}$", event.published):
            raise ValueError("Нужны URL и дата публикации")
        at = now()
        action = recommend(event) if notify else None
        payload = asdict(event)
        # UI display position and notification identity use distinct keys.
        revision = signature({k: v for k, v in payload.items() if k not in {"baseline", "company"}})
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM events WHERE id=?", (event.key,)).fetchone()
            if old and (not replace_existing or old["revision"] == revision or event.baseline):
                return False
            if old:
                payload["baseline"] = decode_event(old["body"]).baseline
            db.execute("""
                INSERT INTO events VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  published=excluded.published,changed=excluded.changed,revision=excluded.revision,body=excluded.body
            """, (event.key, event.published, old["observed"] if old else at, at, revision, write_json(payload)))
            news_age = (datetime.now(MSK).date() - date.fromisoformat(event.published)).days
            factual_update = event.stage == "fact" and event.kind in {
                "expansion", "deployment", "pilot_completed", "grant_support", "support_awarded",
            } and 0 <= news_age <= 45
            if notify and event.company and event.company.active and (factual_update or (action and 0 <= news_age <= 45)):
                self.queue_company_check(event.company.inn, event.key, db=db)
            if notify and event.company and event.company.active and (action or factual_update):
                key = signature([event.episode or event.key, event.company.inn, event.stage,
                                 action["rule"]["id"] if action else event.kind,
                                 [p["id"] for p in action["products"]] if action else [],
                                 event.facts.get("Сумма на дату среза")])
                notification = {"inn": event.company.inn, "company": event.company.name,
                                "event": event.title,
                                "signal": action["headline"] if action else "Новое подтверждённое событие",
                                "kind": action["kind"] if action and action["kind"] != "clarify" else "event",
                                "url": event.url}
                db.execute("INSERT OR IGNORE INTO notifications(event_id,business_key,body,created_at) VALUES(?,?,?,?)",
                           (event.key, key, write_json(notification), at))
        return True

    def notifications(self):
        with self.connection() as db:
            rows = db.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 50").fetchall()
            unread = db.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]
        items = []
        for row in rows:
            body = json.loads(row["body"])
            items.append({"id": row["id"], "event_id": row["event_id"], "created_at": row["created_at"],
                          "read_at": row["read_at"], **body, **source_links(body.get("url"))})
        return {"items": items, "unread": unread}

    def read_notifications(self, through):
        with self.connection() as db:
            db.execute("UPDATE notifications SET read_at=? WHERE read_at IS NULL AND id<=?", (now(), through))
