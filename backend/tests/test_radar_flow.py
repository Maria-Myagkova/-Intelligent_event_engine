from datetime import datetime, timezone
from types import SimpleNamespace
from xml.etree.ElementTree import fromstring

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.ingestion import identity, rbc
from app.ingestion.enrichment import assessment, event_period
from app.ingestion.feeds import procurement_notice
from app.ingestion.income import parse_income
from app.models import Document, Event, RadarAssessment, SourceRecord
from app.radar_api import index_rows, fetch_card

NOW = datetime(2026, 12, 5, 9, tzinfo=timezone.utc)
URL = 'https://www.rbc.ru/business/05/12/2026/test'


def event(**updates):
    item = SimpleNamespace(
        event_type='business_expansion', company_name='ООО «Тест»', modality='fact',
        inn=None, facts={'subject_role': 'company', 'event_quote': 'Компания открыла цех.',
                         'details': [], 'amount': None})
    for key, value in updates.items():
        setattr(item, key, value)
    return item


def test_full_text_rss_keeps_actual_body_and_timestamp():
    xml = f'''<item xmlns:rbc="https://www.rbc.ru"><title>Пример</title><link>{URL}</link>
    <pubDate>Sat, 05 Dec 2026 09:00:00 +0300</pubDate>
    <description>Краткий анонс</description><rbc:full-text><![CDATA[<p>ООО «Пример» открыло новый цех.</p>]]></rbc:full-text>
    </item>'''
    record = rbc.parse_item(fromstring(xml))
    assert record.text == 'Пример\nООО «Пример» открыло новый цех.'
    assert record.queue_for_llm and record.published_at.hour == 9
    assert record.published_at.utcoffset().total_seconds() == 10800
    with pytest.raises(ValueError):
        rbc.parse_item(fromstring(xml.replace('<rbc:full-text>', '<missing>').replace('</rbc:full-text>', '</missing>')))


@pytest.mark.parametrize('kind,role', [('support_program', 'program'), ('industry_change', 'industry')])
def test_market_observation_does_not_require_company_inn(kind, role):
    item = event(event_type=kind, facts={'subject_role': role})
    assert assessment(item, SimpleNamespace(published_at=NOW), {'status': 'not_applicable'}, NOW) == ('market', [])


def test_no_inn_plan_history_unknown_class_and_conflict_are_not_ready():
    doc = SimpleNamespace(published_at=NOW)
    assert assessment(event(), doc, {'status': 'unresolved', 'reason': 'no_corroborated_inn'}, NOW) == (
        'review', ['no_corroborated_inn'])
    assert assessment(event(), doc, {'status': 'ambiguous', 'reason': 'conflicting_inns'}, NOW)[0] == 'review'
    identified = {'status': 'verified'}
    assert assessment(event(), doc, identified, NOW) == ('ready', [])
    assert 'plan' in assessment(event(modality='plan'), doc, identified, NOW)[1]
    assert 'unmapped_type' in assessment(event(event_type='other_business_event'), doc, identified, NOW)[1]
    old = event(facts={'event_quote': 'В прошлом году открыли магазин.', 'details': []})
    assert event_period(old, NOW) == ('2025', 'relative_year')
    assert 'historical' in assessment(old, doc, identified, NOW)[1]


def test_same_name_search_retains_candidates_and_does_not_auto_assign_inn(monkeypatch):
    candidates = [{'i': '6670413597', 'o': '1136670026790', 'n': 'ООО «Тест»', 'c': 'ООО «Тест»', 'rn': '66'}]
    monkeypatch.setattr(identity, 'lookup_egrul', lambda *args: {'candidates': candidates, 'status': 'available'})
    item = event()
    result = identity.identify(None, None, item, SimpleNamespace(text='ООО «Тест» открыло цех.', source_url=URL),
                               [], NOW, {})
    assert result['status'] == 'unresolved' and 'inn' not in result
    assert result['candidates'][0]['inn'] == '6670413597'
    assert result['reason'] == 'name_candidates_need_corroboration'


def test_procurement_notice_preserves_terms_without_supplier():
    row = procurement_notice({
        'purchase_number': '123', 'eis_url': 'https://zakupki.gov.ru/test',
        'title': 'Ремонт', 'price': '100', 'contract_guarantee': {'required': True, 'part': '10'},
        'delivery_term': 'до 2027 года', 'application_deadline': '2026-12-11T10:00:00+03:00',
    }, 'https://sprosradar.ru/api/tenders')
    assert row.facts['contract_guarantee']['part'] == '10'
    assert row.raw['delivery_term'] == 'до 2027 года'
    assert row.inn is None and row.facts['supplier_inn'] is None and not row.queue_for_llm


def test_income_preserves_report_period_and_never_calls_it_revenue():
    node = fromstring('<Документ ИдДок="x" ДатаДок="25.11.2026" ДатаСост="31.12.2025">'
                      '<СведНП ИННЮЛ="6670413597" НаимОрг="Пример"/>'
                      '<СведДохРасх СумДоход="321332000" СумРасход="262946000"/></Документ>')
    inn, facts = parse_income('real-format.xml', node, NOW.date().replace(month=11, day=25))
    assert inn == '6670413597' and facts['source_as_of'] == '2025-12-31'
    assert facts['income_kopecks'] == 32133200000 and facts['measure'] == 'total_income_and_expenses'
    assert 'revenue' not in facts


def test_identity_supports_individual_entrepreneur_registration():
    assert identity.legal_ogrn('310784706900493')
    assert not identity.legal_ogrn('310784706900494')
    assert identity.legal_ogrn('1136670026790')
    assert identity.entity_key('ИП Иванов Иван Иванович') == identity.entity_key('Иванов Иван Иванович')


def test_radar_excludes_manual_documents_and_superseded_source_versions():
    engine = create_engine('sqlite://', poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        docs = []
        for index in range(3):
            doc = Document(title='Пример', text='Компания открыла новый цех.', content_hash=str(index) * 64,
                           source_id='rbc' if index != 2 else 'manual_text', status='done')
            db.add(doc)
            db.flush()
            item = Event(document_id=doc.id, event_type='business_expansion', company_name='Пример', modality='fact',
                         facts={'event_quote': doc.text}, evidence=[], issues=[])
            db.add(item)
            docs.append(doc)
        db.flush()
        for index, doc in enumerate(docs[:2]):
            db.add(SourceRecord(source_id='rbc', external_id='same-article', revision=index + 1,
                source_version=str(index), kind='news_text', title=doc.title, text=doc.text, source_url=URL,
                fetch_url=URL, mime_type='text/plain', initial_snapshot=True, facts={}, raw={}, document_id=doc.id))
        db.flush()
        rows = db.execute(select(index_rows())).all()
        assert len(rows) == 1 and rows[0].kind == 'text'
        card = fetch_card(db, rows[0].kind, rows[0].record_id)
        assert card['lane'] == 'review' and card['inn'] is None and card['source']['name'] == 'РБК'
    engine.dispose()
