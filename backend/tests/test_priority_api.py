from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import priority_api
from app.db import Base
from app.main import app
from app.models import DebtBalance, DebtRelease

INN = '6670413597'


@pytest.mark.parametrize('previous_total, expected', [(None, 'T001'), (100, 'T002'), (200, None), (400, None)])
def test_tax_observation_uses_two_published_snapshots(previous_total, expected):
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for id_, as_of, published in (
            ('previous', '2026-10-01', '2026-10-25'),
            ('current', '2026-11-01', '2026-11-25'),
            ('future', '2026-12-01', '2026-12-25'),
        ):
            db.add(DebtRelease(
                id=id_, as_of=date.fromisoformat(as_of), published_on=date.fromisoformat(published),
                source_url=f'https://www.nalog.gov.ru/{id_}', schema_url='https://www.nalog.gov.ru/schema',
                fingerprint=id_, records_read=100,
            ))

        for release_id, amount in [('previous', previous_total), ('current', 200), ('future', 400)]:
            if amount is not None:
                db.add(DebtBalance(release_id=release_id, inn=INN, company_name='ООО Тест',
                                   total_kopecks=amount, xml_file='debt.xml', record_id=release_id))
        db.commit()

        observations, evidence = priority_api.tax_observations(db, INN, date(2026, 12, 5))
        if expected is None:
            assert observations == evidence == []
        else:
            assert observations[0].trigger_id == expected
            assert observations[0].event_date == date(2026, 11, 25)
            assert observations[0].verified
            assert [item['published_balance_kopecks'] for item in evidence] == [200, previous_total]

        assert priority_api.tax_observations(db, INN, date(2026, 11, 24)) == ([], [])
    engine.dispose()


def test_preview_preserves_input_provenance_and_hides_fallback_score(monkeypatch, tmp_path):
    monkeypatch.setattr(priority_api.settings, 'radar_scoring_dir', str(tmp_path))

    def score(payload):
        assert payload['provenance'] == 'submitted_preview'
        assert payload['as_of'] == '2026-12-05'
        return {
            'priority': {
                'opportunity': {'score_1_100': 76, 'covered_triggers': 2},
                'risk': {'score_1_100': 50, 'covered_triggers': 0},
            },
        }

    monkeypatch.setattr(priority_api, 'load_scorer', lambda _: SimpleNamespace(score=score))
    with TestClient(app) as client:
        response = client.post('/api/v1/radar/priority/preview', json={
            'company_id': 'DEMO', 'as_of': '2026-12-05', 'provenance': 'synthetic',
        })
        assert response.status_code == 200
        result = response.json()
        assert result['input_provenance'] == 'synthetic'
        assert result['priority']['opportunity'] == {
            'score_1_100': 76, 'covered_triggers': 2, 'status': 'experimental',
        }
        assert result['priority']['risk'] == {
            'score_1_100': None, 'covered_triggers': 0, 'status': 'insufficient_data',
        }
        assert client.post('/api/v1/radar/priority/preview', json={
            'company_id': 'DEMO', 'as_of': '2026-12-05', 'covered_triggers': ['T114'],
        }).status_code == 422


def test_preview_is_optional(monkeypatch):
    monkeypatch.setattr(priority_api.settings, 'radar_scoring_dir', '')
    with TestClient(app) as client:
        response = client.post('/api/v1/radar/priority/preview', json={
            'company_id': 'DEMO', 'as_of': '2026-12-05',
        })
        assert response.status_code == 503
        assert client.get('/health').status_code == 200
