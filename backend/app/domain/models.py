
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlsplit
import json
import re

MSK = timezone(timedelta(hours=3))
FNS_REGISTRIES = {
    'rmsp.nalog.ru': 'https://rmsp.nalog.ru/search.html',
    'rmsp-pp.nalog.ru': 'https://rmsp-pp.nalog.ru/',
}
FNS_RELEASE = re.compile(r'/opendata/(7707329152-[a-z0-9]+)/data-\d{8}-structure-\d{8}\.zip')


def source_links(url):
    """Expose the public source page and keep the original release or record for verification."""
    if url:
        parsed = urlsplit(url)
        if parsed.scheme == 'https' and parsed.netloc in {'file.nalog.ru', 'data.nalog.ru'}:
            release = FNS_RELEASE.fullmatch(parsed.path)
            if release:
                return {'url': f'https://www.nalog.gov.ru/opendata/{release[1]}/', 'release_url': url}
        if parsed.scheme == 'https' and parsed.netloc in FNS_REGISTRIES and parsed.path == '/search-proc.json':
            return {'url': FNS_REGISTRIES[parsed.netloc], 'record_url': url}
    return {'url': url}


def source_evidence(evidence):
    return [{**proof, **source_links(proof['url'])} if proof.get('url') else proof for proof in evidence]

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
    demo_case: bool = False
