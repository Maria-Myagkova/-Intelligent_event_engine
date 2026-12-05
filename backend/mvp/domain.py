
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

MSK = timezone(timedelta(hours=3))

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def iso_day(value):
    if not value:
        return None
    text = str(value)
    for fmt, size in (("%Y-%m-%d", 10), ("%d.%m.%Y", 10)):
        try:
            return datetime.strptime(text[:size], fmt).date().isoformat()
        except ValueError:
            pass
    return None

def signature(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def rub(value):
    from decimal import Decimal
    return f"{Decimal(str(value)):,.2f}".replace(",", " ").replace(".", ",") + " ₽"

@dataclass(frozen=True)
class Company:
    inn: str
    name: str
    role: str
    aliases: tuple[str, ...]
    url: str
    registry_url: str
    active: bool
    category: str | None = None
    okved: str | None = None
    source_as_of: str | None = None

@dataclass
class Event:
    key: str
    kind: str
    title: str
    description: str
    source: str
    url: str
    published: str
    occurred: str | None = None
    stage: str = "fact"
    company: Company | None = None
    facts: dict = field(default_factory=dict)
    evidence: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    method: str = "Правила по полям источника"
    scope: str = "company"
    episode: str | None = None
    baseline: bool = False
