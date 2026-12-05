
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import date, datetime
from pathlib import Path
import json
import re
import sqlite3

from .domain import Company, Event, MSK, now, signature, source_evidence, source_links
from .rules import TRIGGER_BY_KIND, recommend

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

def card(event, observed, current, *, today=None):
    if event.company and event.company.inn in current:
        event = replace(event, company=current[event.company.inn])
    company = event.company
    action = recommend(event, today=today)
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
        "trigger_id": action["rule"]["id"] if action else TRIGGER_BY_KIND.get(event.kind),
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
                CREATE TABLE IF NOT EXISTS notifications (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL,
                  business_key TEXT NOT NULL UNIQUE, body TEXT NOT NULL,
                  created_at TEXT NOT NULL, read_at TEXT
                );
                CREATE TABLE IF NOT EXISTS sources (
                  id TEXT PRIMARY KEY, last_attempt TEXT, last_success TEXT, status TEXT NOT NULL,
                  records INTEGER, detail TEXT, version TEXT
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

    def events(self, lane=None, kind=None, signals=False, since=None, inn=None):
        current = self.companies()
        sql = "SELECT * FROM events"
        conditions, args = [], []
        if since:
            conditions.append("published >= ?")
            args.append(since)
        if inn:
            conditions.append("json_extract(body, '$.company.inn') = ?")
            args.append(inn)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY published DESC, observed DESC, id ASC"
        with self.connection() as db:
            rows = db.execute(sql, args).fetchall()
        cards = [card(decode_event(r["body"]), r["observed"], current) for r in rows]
        return [item for item in cards if (not lane or item["lane"] == lane)
                and (not kind or item["event_type"] == kind) and (not signals or item["action"])]

    def event(self, key):
        with self.connection() as db:
            row = db.execute("SELECT * FROM events WHERE id=?", (key,)).fetchone()
        return card(decode_event(row["body"]), row["observed"], self.companies()) if row else None

    def has_event(self, key):
        with self.connection() as db:
            return db.execute("SELECT 1 FROM events WHERE id=?", (key,)).fetchone() is not None

    def observations(self):
        with self.connection() as db:
            rows = db.execute('SELECT body, observed, changed FROM events ORDER BY published, id').fetchall()
        return [(decode_event(row['body']), row['observed'], row['changed']) for row in rows]

    def add(self, event, notify=True):
        if not event.url or not re.match(r"^\d{4}-\d{2}-\d{2}$", event.published):
            raise ValueError("Нужны URL и дата публикации")
        at = now()
        action = recommend(event)
        payload = asdict(event)
        # UI display position and notification identity use distinct keys.
        revision = signature({k: v for k, v in payload.items() if k not in {"baseline", "company"}})
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM events WHERE id=?", (event.key,)).fetchone()
            if old and (old["revision"] == revision or event.baseline):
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
            if notify and event.company and event.company.active and (action or factual_update):
                key = signature([event.episode or event.key, event.company.inn, event.stage,
                                 action["rule"]["id"] if action else event.kind,
                                 [p["id"] for p in action["products"]] if action else [],
                                 event.facts.get("Сумма на дату среза")])
                notification = {"inn": event.company.inn, "company": event.company.name,
                                "event": event.title,
                                "signal": action["rule"]["product"] if action else "Новое подтверждённое событие",
                                "kind": action["kind"] if action else "event", "url": event.url}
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
