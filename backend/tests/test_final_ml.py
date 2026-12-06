import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.app.main import create_app


def test_final_ml_input_manifest_matches_checkout():
    data = Path(__file__).resolve().parents[2] / 'ml/final/data'
    manifest = json.loads((data / 'manifest.json').read_text(encoding='utf-8'))
    for name, expected in manifest['files'].items():
        assert sha256((data / name).read_bytes()).hexdigest() == expected, name


@pytest.mark.parametrize('target, notebook_target, eligible, queue_count', [
    ('appearance', 'T001', 3912, 392),
    ('material_growth', 'T002 существенный рост', 1865, 187),
])
def test_fns_queue_matches_checked_notebook(tmp_path, target, notebook_target, eligible, queue_count):
    file = Path(__file__).resolve().parents[2] / 'ml/final/results/fns_next_frozen_scores.csv.gz'
    with gzip.open(file, 'rt', encoding='utf-8-sig', newline='') as stream:
        checked = sorted((row for row in csv.DictReader(stream)
                          if row['target'] == notebook_target and row['in_top_10'] == 'True'),
                         key=lambda row: (-float(row['score']), int(row['tie'])))
    with TestClient(create_app(tmp_path, live=False, seed=False, access_enabled=False)) as client:
        response = client.get('/api/v1/radar/ml/fns-queue', params={'target': target, 'limit': 3, 'offset': 2})
        assert response.status_code == 200
        queue = response.json()
        assert (queue['eligible'], queue['total'], queue['as_of'], queue['target_release']) == (
            eligible, queue_count, '2026-11-25', '2026-12-25')
        for rank, (actual, expected) in enumerate(zip(queue['items'], checked[2:5], strict=True), 3):
            assert actual['rank'] == rank and actual['company_id'] == expected['company_id']
            assert actual['score'] == pytest.approx(float(expected['score']), abs=1e-10)
        overview = client.get('/api/v1/radar/ml/benchmark').json()
        assert (overview['fns']['baseline_hits'], overview['fns']['model_hits'], overview['fns']['checks']) == (22, 65, 166)


def test_publication_analysis_returns_a_candidate_without_recording_an_event(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False, access_enabled=False)) as client:
        result = client.post('/api/v1/radar/ml/publication', json={
            'title': 'На заводе запустили линию роботизированной сварки',
            'excerpt': 'В действующем цехе установили промышленный робот и ввели комплекс в эксплуатацию.',
        })
        assert result.status_code == 200
        # The model proposes expansion. A mention of commissioning alone does
        # not establish this stage, so the interface must request a source check.
        assert result.json() == {'candidate': 'expansion', 'requires_review': True}
        assert client.get('/api/v1/radar/events').json()['total'] == 0
        assert client.get('/api/v1/radar/notifications').json()['unread'] == 0
        assert client.post('/api/v1/radar/ml/publication', json={'title': '  '}).status_code == 422


def test_trigger_benchmark_covers_catalog(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False, access_enabled=False)) as client:
        response = client.get('/api/v1/radar/ml/trigger-benchmark')
        assert response.status_code == 200
        report = response.json()
        assert report['dataset'] == 'scenario' and report['forecast_model'] == 'LightGBM'
        assert report['target_count'] == 113
        assert [row['trigger_id'] for row in report['items']] == [f'T{i:03}' for i in range(1, 114)]
        assert {row['n'] for row in report['items']} == {4800}
        assert {row['trigger_id'] for row in report['items'] if row['public_ap'] is not None} == {'T001', 'T002'}
