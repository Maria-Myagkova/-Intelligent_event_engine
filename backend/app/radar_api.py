"""One read-only feed for the analyst and the downstream product module."""
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.orm import Session

from .db import get_db
from .ingestion.api import latest_records
from .ingestion.enrichment import ISSUES, TEXT_SOURCES, event_period
from .ingestion.repository import resolution
from .models import DebtBalance, DebtRelease, Document, Event, RadarAssessment, SourceRecord

router = APIRouter(prefix='/api/v1/radar', tags=['Radar handoff'])
Lane = Literal['ready', 'review', 'market']
SOURCES = {'corp_msp': 'Корпорация МСП', 'fns_debt': 'ФНС', 'eis': 'ЕИС',
           'trudvsem': 'Работа России', 'ria': 'РИА Новости', 'rbc': 'РБК'}
FIELDS = {
    'stage': 'Стадия', 'contract_number': 'Номер договора', 'advance_percent': 'Аванс, %',
    'payment_days': 'Срок оплаты, дней', 'address': 'Адрес', 'region': 'Регион',
    'industry': 'Отрасль', 'okved': 'ОКВЭД', 'country': 'Страна', 'counterparty': 'Контрагент',
    'parent_company': 'Холдинг', 'project': 'Проект', 'program_name': 'Программа',
    'eligibility': 'Условия участия', 'application_period': 'Срок заявки',
    'payment_terms': 'Условия оплаты', 'case_number': 'Номер дела', 'hiring_change': 'Динамика найма',
    'capital_change': 'Изменение капитала', 'trade_direction': 'Направление ВЭД',
    'amount_basis': 'Сумма по источнику', 'object_count': 'Количество объектов', 'grant_terms': 'Условия гранта',
}


def public_records():
    return latest_records().where(SourceRecord.source_id.in_(TEXT_SOURCES))


def active_debt():
    latest_snapshot = select(func.max(SourceRecord.source_as_of)).where(SourceRecord.source_id == 'fns_debt').scalar_subquery()
    return latest_records().where(SourceRecord.source_id == 'fns_debt', SourceRecord.kind == 'tax_debt',
                                  SourceRecord.source_as_of == latest_snapshot)


def text_lane():
    return func.coalesce(RadarAssessment.lane, 'review')


def index_rows():
    sources = public_records().with_only_columns(SourceRecord.document_id).order_by(None)
    from_text = select(
        Event.id.label('record_id'), literal('text').label('kind'), text_lane().label('lane'),
        RadarAssessment.inn.label('inn'), Event.event_type.label('event_type'),
        func.coalesce(Document.published_at, Event.observed_at).label('sort_at'),
    ).join(Document, Document.id == Event.document_id).outerjoin(RadarAssessment,
        RadarAssessment.event_id == Event.id).where(Document.id.in_(sources))
    debt = active_debt().with_only_columns(
        SourceRecord.id.label('record_id'), literal('source').label('kind'), literal('ready').label('lane'),
        SourceRecord.inn.label('inn'), literal('tax_debt').label('event_type'),
        func.coalesce(SourceRecord.published_at, SourceRecord.observed_at).label('sort_at'),
    )
    return union_all(from_text, debt).subquery()


def rubles(kopecks):
    return format(Decimal(kopecks) / 100, '.2f') if kopecks is not None else None


def display_facts(facts):
    rows = []
    if facts.get('amount'):
        code = (facts.get('currency') or {}).get('value')
        rows.append({'label': 'Сумма', 'value': f"{facts['amount']['value']} {code or ''}".strip()})
    for key, value in facts.items():
        if key in FIELDS and isinstance(value, dict) and value.get('value') is not None:
            rows.append({'label': FIELDS[key], 'value': value['value']})
    for fact in facts.get('details', []):
        if fact['kind'] in FIELDS:
            row = {'label': FIELDS[fact['kind']], 'value': fact['value']}
            if row not in rows:
                rows.append(row)
    return rows


def source_link(record):
    return {'id': record.id, 'name': SOURCES.get(record.source_id, record.source_id),
            'url': record.source_url, 'published_at': record.published_at,
            'source_as_of': record.source_as_of, 'observed_at': record.observed_at,
            'version': record.source_version, 'external_id': record.external_id,
            'initial_snapshot': record.initial_snapshot}


def context_for(db, inn, own_source_id):
    rows = latest_records().where(SourceRecord.inn == inn, SourceRecord.id != own_source_id,
        SourceRecord.kind.in_(['vacancy_observed', 'procurement_contract']))
    records = db.scalars(rows.order_by(SourceRecord.observed_at.desc()).limit(5))
    result = [{'type': record.kind, 'title': record.title,
               'date': record.facts.get('created_on') or record.facts.get('signed_on'),
               'url': record.source_url} for record in records]
    debt = db.execute(select(DebtRelease, DebtBalance).join(DebtBalance, DebtBalance.release_id == DebtRelease.id)
                      .where(DebtBalance.inn == inn).order_by(DebtRelease.as_of.desc()).limit(2))
    result.extend({'type': 'tax_balance', 'title': 'Сумма в выпуске ФНС', 'date': release.as_of,
                   'value': rubles(balance.total_kopecks), 'currency': 'RUB', 'url': release.source_url,
                   'locator': {'xml_file': balance.xml_file, 'record_id': balance.record_id}}
                  for release, balance in debt)
    income = db.scalars(latest_records().where(SourceRecord.inn == inn, SourceRecord.kind == 'annual_income')
                        .order_by(SourceRecord.source_as_of.desc()).limit(1)).first()
    if income:
        for key, title in [('income_kopecks', 'Доходы по раскрытию ФНС'), ('expense_kopecks', 'Расходы по раскрытию ФНС')]:
            result.append({'type': 'annual_income', 'title': title, 'date': income.source_as_of,
                           'value': rubles(income.facts[key]), 'currency': 'RUB', 'url': income.source_url,
                           'locator': {'xml_file': income.facts['xml_file'], 'record_id': income.facts['record_id']}})
    return result


def text_card(db, event, doc, entry, record, detail):
    identity = entry.identity if entry else {'status': 'unresolved', 'evidence': []}
    lane = entry.lane if entry else 'review'
    period, precision = event_period(event, record.published_at)
    source = source_link(record)
    return {
        'id': 'text:' + event.id, 'lane': lane, 'event_type': event.event_type, 'modality': event.modality,
        'subject': event.company_name, 'inn': entry.inn if entry else None,
        'description': event.facts['event_quote'], 'period': period, 'period_precision': precision,
        'source': source, 'identity': identity, 'observed_at': event.observed_at,
        'rules_status': 'awaiting_rules' if lane == 'ready' else 'not_routed',
        'display_facts': display_facts(event.facts),
        'review_reasons': [ISSUES.get(issue, issue) for issue in (entry.issues if entry else ['pending'])],
        **({'facts': event.facts, 'evidence': event.evidence, 'document_id': doc.id,
            'context': context_for(db, entry.inn, record.id) if entry and entry.inn else []} if detail else {}),
    }


def debt_card(db, record, detail):
    data = record.facts
    status = resolution(db, inn=record.inn, as_of=record.source_as_of)
    company = status.get('company')
    subject = company['name'] if company else f'ИНН {record.inn}'
    labels = ('Сумма по последнему выпуску', 'Сумма по предыдущему выпуску', 'Изменение')
    fields = ('current_total_kopecks', 'previous_total_kopecks', 'change_kopecks')
    current = data['current']
    evidence = [{'field': 'source_as_of', 'kind': 'xml', 'url': row['url'],
                 'quote': f"Выпуск на {row['source_as_of']}", 'locator': {
                     'xml_file': row['xml_file'], 'record_id': row['record_id'], 'paths': row['paths']}}
                for row in (current, data.get('previous')) if row]
    identity = {'status': 'verified' if company else 'source_inn', 'company': company,
                'registry': {**status, 'date': status.get('registry_as_of')}, 'evidence': []}
    if company:
        identity['evidence'].append({'kind': 'sme_registry', 'url': company['source']['url'],
                                     'quote': f'{subject} · ИНН {record.inn}'})
    return {
        'id': 'source:' + record.id, 'lane': 'ready', 'event_type': 'tax_debt', 'modality': 'fact',
        'subject': subject, 'inn': record.inn, 'description': record.text,
        'period': record.source_as_of, 'period_precision': 'snapshot', 'source': source_link(record),
        'observed_at': record.observed_at, 'identity': identity, 'rules_status': 'awaiting_rules',
        'display_facts': [{'label': label, 'value': f'{rubles(data[field])} RUB'}
                          for field, label in zip(fields, labels) if data.get(field) is not None],
        'review_reasons': [],
        **({'facts': data, 'evidence': evidence, 'context': context_for(db, record.inn, record.id)} if detail else {}),
    }


def fetch_card(db, kind, record_id, detail=False):
    if kind == 'source':
        record = db.scalar(active_debt().where(SourceRecord.id == record_id))
        return debt_card(db, record, detail) if record else None
    if kind != 'text':
        return None
    row = db.execute(select(Event, Document, RadarAssessment).join(Document, Document.id == Event.document_id)
        .outerjoin(RadarAssessment, RadarAssessment.event_id == Event.id).where(Event.id == record_id)).one_or_none()
    if not row:
        return None
    event, doc, entry = row
    record = db.scalar(public_records().where(SourceRecord.document_id == doc.id)
                       .order_by(SourceRecord.observed_at.desc(), SourceRecord.id).limit(1))
    return text_card(db, event, doc, entry, record, detail) if record else None


@router.get('/events')
def feed(lane: Lane = 'ready', inn: str | None = Query(default=None, pattern=r'^(?:[0-9]{10}|[0-9]{12})$'),
         event_type: str | None = Query(default=None, max_length=50),
         limit: int = Query(default=20, ge=1, le=50), offset: int = Query(default=0, ge=0),
         db: Session = Depends(get_db)):
    index = index_rows()
    query = select(index)
    if inn:
        query = query.where(index.c.inn == inn)
    if event_type:
        query = query.where(index.c.event_type == event_type)
    scope = query.subquery()
    counts = dict(db.execute(select(scope.c.lane, func.count()).group_by(scope.c.lane)).all())
    rows = db.execute(query.where(index.c.lane == lane)
                      .order_by(index.c.sort_at.desc(), index.c.record_id)
                      .limit(limit).offset(offset)).all()
    return {'items': [card for row in rows if (card := fetch_card(db, row.kind, row.record_id))],
            'counts': {name: counts.get(name, 0) for name in ('ready', 'review', 'market')},
            'total': counts.get(lane, 0), 'limit': limit, 'offset': offset}


@router.get('/events/{radar_id}')
def detail(radar_id: str, db: Session = Depends(get_db)):
    kind, _, record_id = radar_id.partition(':')
    item = fetch_card(db, kind, record_id, detail=True)
    if item is None:
        raise HTTPException(404, 'Актуальная запись не найдена')
    return item
