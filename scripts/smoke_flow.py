"""Real local API/worker/PostgreSQL/MAI/webhook flow, synthetic data only."""
import json
import time
from io import BytesIO
from pathlib import Path
import httpx
from docx import Document


def wait_document(client, document_id, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        doc = client.get(f'/api/v1/documents/{document_id}').raise_for_status().json()
        if doc['status'] not in ['queued', 'processing']:
            return doc
        time.sleep(1)
    raise RuntimeError('Document processing deadline exceeded')


def main():
    word = Document()
    word.add_paragraph('СИНТЕТИЧЕСКИЙ КОНТРАКТ ДЛЯ ПРОВЕРКИ. Компания и сделка вымышлены; ИНН только для проверки формата.')
    word.add_paragraph('4 декабря 2026 года ООО «Тестовый поставщик» заключило контракт № ТЕСТ-2026-41 на поставку деталей. '
        'Поставщик: ООО «Тестовый поставщик», ИНН 7707083893. Заказчик: АО «Тестовый заказчик». Контракт подписан сторонами.')
    table = word.add_table(rows=3, cols=2)
    for row, values in zip(table.rows, [('Стоимость поставки', '2 500 000 рублей'), ('Аванс по договору', '20%'),
                                      ('Оплата после приёмки', 'В течение 30 дней')]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    stream = BytesIO(); word.save(stream)
    cases = [
        ('Синтетический контракт — проверка DOCX.docx', stream.getvalue(), 'contract_signed'),
        ('Синтетический налоговый релиз.json', json.dumps({'disclaimer': 'Синтетический пример, не реальные сведения',
            'company': 'ООО «Тестовый поставщик»', 'inn': '7707083893',
            'text': 'По состоянию на 01.12.2026 у ООО «Тестовый поставщик», ИНН 7707083893, отражена налоговая задолженность 150 000 рублей. Дата возникновения долга неизвестна.'}, ensure_ascii=False).encode(), 'tax_debt'),
    ]
    report = []
    with httpx.Client(base_url='http://127.0.0.1:8000', timeout=20, trust_env=False) as client:
        for name, content, expected_type in cases:
            created = client.post('/api/v1/documents/upload', files={'file': (name, content)}).raise_for_status().json()
            doc = wait_document(client, created['id'])
            events = client.get('/api/v1/events', params={'document_id': doc['id']}).raise_for_status().json()['items']
            assert doc['status'] == 'done', doc.get('error')
            found = next((e for e in events if e['event_type'] == expected_type), None)
            assert found is not None, 'Expected event not found'
            assert found['inn'] == '7707083893' and found['verification'] == 'needs_review'
            if expected_type == 'contract_signed':
                for field, expected in [('amount', '2500000'), ('advance_percent', '20'), ('payment_days', '30')]:
                    assert found['facts'][field]['value'] == expected, field
            else:
                assert found['facts']['source_as_of']['value'] == '2026-12-01'
                assert found['facts']['event_date'] is None
            for evidence in found['evidence']:
                assert doc['text'][evidence['start']:evidence['end']] == evidence['quote']
            repeated = client.post('/api/v1/documents/upload', files={'file': (name, content)}).raise_for_status().json()
            assert repeated['duplicate'] and repeated['id'] == doc['id']
            feedback = client.post(f"/api/v1/events/{found['id']}/feedback", json={'category': 'useful', 'comment': 'Синтетический сквозной тест; проверены поля и цитаты.'})
            feedback.raise_for_status()
            deadline = time.monotonic() + 20
            while True:
                notifications = client.get('/api/v1/notifications').raise_for_status().json()
                notice = next((n for n in notifications if n['document_id'] == doc['id']), None)
                if notice and notice['state'] == 'delivered':
                    break
                if time.monotonic() > deadline:
                    raise AssertionError('Test webhook delivery did not complete')
                time.sleep(1)
            row = {'document_id': doc['id'], 'file': name, 'type': expected_type, 'events': len(events),
                   'seconds': doc['processing_meta']['elapsed_seconds'],
                   'input_tokens': doc['processing_meta']['input_tokens'], 'output_tokens': doc['processing_meta']['output_tokens'],
                   'duplicate_prevented': True, 'webhook': notice['state'], 'evidence_valid': True}
            report.append(row); print(json.dumps(row, ensure_ascii=False), flush=True)
    out = Path('.codex-tmp/flow-report.json')
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
