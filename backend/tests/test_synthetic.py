from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.mvp import synthetic
from backend.mvp.main import create_app


def test_synthetic_snapshots_are_filtered_and_stay_out_of_the_live_feed(tmp_path, monkeypatch):
    first = 'SYN-PSB-000001'
    second = 'SYN-PSB-000002'
    cutoff = date(2026, 12, 1)
    panel = SimpleNamespace(cutoff=[cutoff.toordinal()] * 2, split=[0, 1], sector=[0, 0])
    dataset = synthetic.Dataset(
        panel=panel, companies={first: 0, second: 1}, cohorts=('train', 'test'),
        sectors=('robotics',), feature_names=(), trigger_ids=(),
        archived_scores={second: {'opportunity': 80, 'risk': 30}},
    )
    monkeypatch.setenv('RADAR_SCORING_DIR', str(tmp_path))
    monkeypatch.setattr(synthetic, 'load_dataset', lambda directory: dataset)
    monkeypatch.setattr(synthetic, 'predict_snapshot', lambda data, index, directory: {
        'priority': {'opportunity': {'score_1_100': 80}, 'risk': {'score_1_100': 30}},
    })
    monkeypatch.setattr(synthetic, 'replay_context', lambda directory: ({
        'company': [first, second], 'cutoff': [cutoff.toordinal()] * 2,
        'financing_need_day': [0, 10], 'adverse_event_day': [0, 0],
    }, {second: [
        {'document_id': 'visible', 'text': 'Опубликовано вовремя', 'published_at': '2026-11-25',
         'available_at': '2026-11-25'},
        {'document_id': 'delayed', 'text': 'Поступило после среза', 'published_at': '2026-11-30',
         'available_at': '2026-12-03'},
    ]}))

    with TestClient(create_app(tmp_path, live=False, seed=False)) as client:
        base = '/api/v1/radar/priority/synthetic'
        listing = client.get(base, params={'cohort': 'test', 'query': 'syn-psb'}).json()
        assert listing['total'] == 1
        assert listing['dataset_size'] == 2 and listing['archived_scores_count'] == 1
        assert listing['items'][0]['company_id'] == second
        assert client.get(base, params={'offset': 1, 'limit': 1}).json()['items'][0]['company_id'] == second
        assert client.get(base, params={'cohort': 'unknown'}).status_code == 422
        assert client.get(f'{base}/7707083893').status_code == 404

        response = client.get(f'{base}/{second}')
        assert response.status_code == 200
        company = response.json()
        assert company['provenance'] == 'synthetic_dataset'
        assert [item['document_id'] for item in company['news']] == ['visible']
        assert company['simulated_outcomes']['financing_need_day'] == 10
        assert company['priority']['opportunity']['score_1_100'] == 80
        assert client.get('/api/v1/radar/events').json()['total'] == 0
        assert client.get('/api/v1/radar/notifications').json()['unread'] == 0
