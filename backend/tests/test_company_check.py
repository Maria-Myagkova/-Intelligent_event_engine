from datetime import datetime, timedelta
import json

import httpx
from fastapi.testclient import TestClient

from backend.app.services.company_check import extract_context
from backend.app.domain.models import Company, Event, MSK
from backend.app.main import create_app
from backend.app.services.recommendations import recommend
from backend.app.repositories.store import Store, timeline


def test_existing_company_card_exposes_independent_sources(tmp_path):
    with TestClient(create_app(tmp_path, live=False, access_enabled=False)) as client:
        key = 'news:b2e8e71a71601b1da1963e0d'
        card = client.get(f'/api/v1/radar/events/{key}').json()
        assert card['inn'] == '5905062274'
        history = card['company_history']
        assert any(item['type'] == 'expansion' and item['source'] == 'ЦРБП' for item in history)
        finance = next(item for item in history if item['source'] == 'ФНС · Доходы и расходы')
        assert finance['description']
        assert all(fact['value'].endswith('₽') for fact in finance['facts'])
        assert {fact['label'] for fact in finance['facts']} == {'Доходы по записи', 'Расходы по записи'}
        assert all(item['id'] != key and not item['url'].endswith('.zip') for item in history)
        assert len(card['action']['products']) == 2
        history_by_inn = client.get('/api/v1/radar/companies/5036173648/history').json()['items']
        assert len(history_by_inn) > 1
        assert all(not item['url'].endswith('.zip') for item in history_by_inn)
        assert client.get('/api/v1/radar/companies/0000000000/history').status_code == 404
        assert client.post(f'/api/v1/radar/company-checks/{key}').status_code == 409


def test_history_keeps_one_snapshot_per_series_and_distinct_support_records():
    def record(key, kind, published, occurred=None):
        return Event(key, kind, kind, 'Описание', 'ФНС', 'https://www.nalog.gov.ru/', published, occurred)

    november = record('debt-november', 'tax_debt', '2026-11-25', '2026-11-01')
    raised = record('debt-raised', 'tax_debt_change', '2026-11-25', '2026-11-01')
    october = record('debt-october', 'tax_debt', '2026-10-25', '2026-10-01')
    recent_financial = record('finance-new', 'financial_snapshot', '2026-11-25', '2025-12-31')
    old_financial = record('finance-old', 'financial_snapshot', '2026-07-01', '2024-12-31')
    grant_a = record('grant-a', 'grant_support', '2026-11-15')
    grant_b = record('grant-b', 'grant_support', '2026-11-15')
    history = [november, raised, recent_financial, grant_a, grant_b, october, old_financial]

    assert [item['id'] for item in timeline(history)] == ['debt-raised', 'finance-new', 'grant-a', 'grant-b']
    assert [item['id'] for item in timeline(history[1:], current=november)] == [
        'finance-new', 'grant-a', 'grant-b', 'debt-october',
    ]


def test_new_signal_queues_once_and_only_matching_project_changes_guidance(tmp_path):
    store = Store(tmp_path)
    company = Company('5905062274', 'Роботех', 'Производитель', ('Роботех',), 'https://example.com',
                      'https://rmsp.nalog.ru/search.html', True)
    store.update_company(company)
    today = datetime.now(MSK).date().isoformat()
    yesterday = (datetime.now(MSK).date() - timedelta(days=1)).isoformat()
    planned = Event('project', 'investment_plan', 'Проект', 'Проект на экспертизе', 'ЦРБП',
                    'https://example.com/project', today, stage='plan', company=company,
                    facts={'project_id': 'A-123', 'project_evidence': True})
    assert store.add(planned)
    assert store.event('project')['company_check']['status'] == 'queued'
    assert not store.queue_company_check(company.inn, planned.key, force=True)
    job = store.claim_company_check()
    assert job['inn'] == company.inn and store.claim_company_check() is None
    store.finish_company_check(job, 'partial', {'model': 'limited'})
    assert store.event('project')['company_check']['report']['model'] == 'limited'
    assert not store.queue_company_check(company.inn, planned.key)

    for reference in ('B-456', 'A-123'):
        store.add(Event(reference, 'funding_raised', 'Выдан заём', 'Выдан заём', 'ЦРБП',
                        f'https://example.com/funding/{reference}', yesterday, stage='context', company=company,
                        facts={'funding_received': True, 'project_id': reference}), notify=False)
        action = store.event('project')['action']
        if reference == 'B-456':
            assert action == recommend(planned)
        else:
            assert 'уже полученное финансирование' in action['next']
            assert action['context_evidence']['url'] == 'https://example.com/funding/A-123'
            assert action == store.events(inn=company.inn, kind='investment_plan')[0]['action']


def test_deepseek_candidates_require_literal_evidence_and_correct_company():
    company = Company('5905062274', 'Роботех', 'Производитель', ('Роботех',), 'https://example.com',
                      'https://rmsp.nalog.ru/search.html', True)
    quote = 'Роботех получил льготный заём на проект № A-123.'
    plan = 'Роботех планирует открыть второй цех и подал заявку на финансирование.'
    other = Company('6311185330', 'Тесвел', 'Интегратор', ('Тесвел',), 'https://example.com/teswel',
                    'https://rmsp.nalog.ru/search.html', True)
    foreign_quote = 'Тесвел запустил новый роботизированный цех.'
    record = {'url': 'https://example.com/news', 'source': 'ЦРБП', 'title': 'Проект Роботеха',
              'published': '2026-12-05', 'body': f'{quote} {plan} {foreign_quote}'}

    def message(kind, stage, evidence):
        return {'type': kind, 'stage': stage, 'quote': evidence, 'company_quote': evidence}

    def model(_):
        events = [message('funding_raised', 'fact', quote), message('funding_raised', 'fact', plan),
                  message('expansion', 'fact', 'Роботех открыл нефтеперерабатывающий завод.'),
                  message('expansion', 'fact', foreign_quote),
                  message('investment_plan', 'plan', plan)]
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({'events': events})}}]})

    roster = {company.inn: company, other.inn: other}
    facts = list(extract_context(record, company, roster, ('test', 'https://ai.itmai.ru/v1', 'test'),
                                 transport=httpx.MockTransport(model)))
    assert [item.kind for item in facts] == ['funding_raised', 'investment_plan']
    assert facts[0].facts['project_id'] == 'A-123'
    assert facts[0].evidence[0]['quote'] == quote
    assert all(item.stage == 'context' and recommend(item) is None for item in facts)
