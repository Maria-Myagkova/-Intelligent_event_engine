"""Prepare automatic document events for handoff, independently of LLM retries."""
import re
from collections import Counter
from datetime import timedelta, timezone

import httpx
from sqlalchemy import and_, or_, select

from ..models import Document, Event, RadarAssessment, SourceRecord
from ..schemas import Candidate
from ..verification import verify
from pydantic import ValidationError
from .identity import identify

TEXT_SOURCES = ('corp_msp', 'ria', 'rbc', 'eis')
ASSESSMENT_VERSION = 'radar-handoff-v2'

ISSUES = {
    'pending': 'Ожидается автоматическая проверка компании',
    'no_corroborated_inn': 'В источниках пока нет однозначной связки с ИНН',
    'source_unavailable': 'Внешний источник реквизитов временно недоступен',
    'conflicting_inns': 'Найдены противоречащие друг другу ИНН',
    'conflicting_ogrn': 'ОГРН в реквизитах и реестре расходятся',
    'subject_inn_not_confirmed': 'Реестр пока не подтвердил связь ИНН с субъектом текста',
    'registry_lookup_unavailable': 'Публичная проверка реестра МСП временно недоступна',
    'not_found_in_public_search': 'По этому ИНН нет подтверждения в публичном поиске МСП',
    'inactive_or_unknown_category': 'В реестре МСП нет активной категории',
    'incomplete_registry_record': 'В ответе реестра не хватает реквизитов',
    'historical': 'Событие относится к прошлому периоду',
    'plan': 'Источник описывает план или предположение',
    'missing_amount': 'Источник не подтвердил сумму или диапазон',
    'missing_tax_period': 'Для налоговой задолженности нужны дата состояния и подтверждённая сумма',
    'unmapped_type': 'Для этого типа события пока нет согласованной схемы передачи в правила',
    'name_candidates_need_corroboration': 'Есть кандидаты ЕГРЮЛ, требуется независимое подтверждение оператора',
    'registry_challenge': 'Реестр запросил проверку доступа, автоматическая привязка отложена',
    'unconfirmed_event': 'Формулировка или стадия события не прошла проверку доказательств',
}


def event_period(event, published_at):
    date = event.facts.get('event_date')
    if date:
        return date['value'], 'day'
    detail = next((d['value'] for d in event.facts.get('details', []) if d['kind'] == 'event_time_reference'), None)
    relative = re.compile(r'\bв прошлом году\b', re.I)
    if published_at and relative.search(detail or event.facts.get('event_quote', '')):
        return str(published_at.astimezone(timezone(timedelta(hours=3))).year - 1), 'relative_year'
    if detail:
        return detail, 'text'
    source_date = event.facts.get('source_as_of')
    return (source_date['value'], 'snapshot') if source_date else (None, None)


def assessment(event, doc, identity, now):
    if event.event_type in {'support_program', 'industry_change'} or event.facts.get('subject_role') in {'industry', 'program'}:
        return 'market', []
    issues = []
    if identity['status'] != 'verified':
        issues.append(identity['reason'])
    period, precision = event_period(event, doc.published_at)
    if ((precision == 'relative_year' and int(period) < now.year)
            or (precision == 'day' and period < (now.date() - timedelta(days=90)).isoformat())
            or (doc.published_at and now - doc.published_at > timedelta(days=90))):
        issues.append('historical')
    if event.modality != 'fact':
        issues.append('plan')
    if event.event_type == 'other_business_event':
        issues.append('unmapped_type')
    if (event.event_type in {'grant_awarded', 'funding_raised'} and not event.facts.get('amount')
            and not any(item['kind'] == 'amount_basis' for item in event.facts.get('details', []))):
        issues.append('missing_amount')
    if event.event_type == 'tax_debt' and not (event.facts.get('amount') and event.facts.get('source_as_of')):
        issues.append('missing_tax_period')
    return ('review' if issues else 'ready'), issues


def assess_events(db, client, settings, now):
    source = select(SourceRecord.id).where(SourceRecord.document_id == Document.id,
        SourceRecord.source_id == Document.source_id).correlate(Document).exists()
    queue = db.execute(select(Event, Document, RadarAssessment).join(Document, Document.id == Event.document_id)
        .outerjoin(RadarAssessment, RadarAssessment.event_id == Event.id)
        .where(Document.source_id.in_(TEXT_SOURCES), source, Document.status.in_(['done', 'needs_review']))
        .where(or_(RadarAssessment.checked_at.is_(None),
                   RadarAssessment.identity['policy_version'].as_string().is_(None),
                   RadarAssessment.identity['policy_version'].as_string() != ASSESSMENT_VERSION,
                   RadarAssessment.checked_at <= now - timedelta(hours=2),
                   and_(RadarAssessment.identity['reason'].as_string().in_(['registry_lookup_unavailable', 'source_unavailable']),
                        RadarAssessment.checked_at <= now - timedelta(minutes=3))))
        .order_by(RadarAssessment.checked_at.asc().nulls_first(), Event.observed_at.desc()).limit(50)).all()
    sites = list(filter(None, (url.strip() for url in settings.source_company_sites.split(','))))
    cached_sites = {}
    counts = Counter()
    for event, doc, existing in queue:
        try:
            identity = identify(db, client, event, doc, sites, now, cached_sites)
        except (httpx.HTTPError, ValueError):
            identity = {'status': 'unresolved', 'reason': 'source_unavailable', 'evidence': []}
        lane, issues = assessment(event, doc, identity, now)
        try:
            candidate = Candidate.model_validate(event.facts)
            if verify(candidate, doc.text)[1]:
                lane, issues = 'review', issues + ['unconfirmed_event']
        except ValidationError:
            lane, issues = 'review', issues + ['unconfirmed_event']
        item = existing or RadarAssessment(event_id=event.id)
        identity['policy_version'] = ASSESSMENT_VERSION
        item.lane, item.inn, item.identity, item.issues = lane, identity.get('inn'), identity, issues
        item.checked_at = now
        db.add(item)
        counts[lane] += 1
    return {'checked_at': now.isoformat()}, {'assessed': len(queue), 'lanes': dict(counts)}
