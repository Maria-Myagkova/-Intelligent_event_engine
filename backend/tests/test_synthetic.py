from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app.api.routes import synthetic
from backend.app.main import create_app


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

    with TestClient(create_app(tmp_path, live=False, access_enabled=False, seed=False)) as client:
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


def test_synthetic_mode_uses_radar_cards_and_keeps_real_data_separate(tmp_path, monkeypatch):
    import numpy as np
    from backend.app.api.routes import radar as main
    from backend.app.domain.models import Company, Event
    from backend.app.services.synthetic_feed import SyntheticFeed

    company = 'SYN-PSB-000001'
    cutoff = date(2026, 12, 1)
    panel = SimpleNamespace(
        company=np.array([company]), cutoff=np.array([cutoff.toordinal()]), split=np.array([0]),
        age=np.array([[1, 2]]), quality=np.array([[.9, .4]]), origin=np.array([[1, 2]]),
    )
    dataset = synthetic.Dataset(panel, {company: 0}, ('test',), (), (), ('T052', 'T113'), {})
    feed = SyntheticFeed(
        dataset, [SimpleNamespace(id='T052', name='Подписан профильный контракт', route='opportunity'),
                  SimpleNamespace(id='T113', name='Испытание прототипа', route='opportunity')],
        np.array([0, 0]), np.array([0, 1]), np.array([cutoff.toordinal() - 1, cutoff.toordinal() - 2]),
        np.array([True, False]), np.array([True, False]), cutoff,
    )
    monkeypatch.setenv('RADAR_SCORING_DIR', str(tmp_path))
    monkeypatch.setattr(main, 'synthetic_feed', lambda directory: feed)

    with TestClient(create_app(tmp_path, live=False, access_enabled=False, seed=False)) as client:
        path = '/api/v1/radar/events'
        query = {'mode': 'synthetic'}
        assert client.get(path).json()['total'] == 0
        assert client.get('/api/v1/radar/synthetic/clock').json()['as_of'] == '2026-12-01'
        data = client.get(path, params={**query, 'limit': 1}).json()
        assert data['total'] == 2 and len(data['items']) == 1
        assert client.get(path, params={**query, 'offset': 1}).json()['items'][0]['lane'] == 'review'
        assert client.get(path, params={**query, 'signals': True}).json()['total'] == 1
        assert client.get(path, params={**query, 'query': '7707083893'}).json()['total'] == 0
        assert client.get(path, params={**query, 'since': '2026-11-29T21:00:00Z'}).json()['total'] == 1
        row = data['items'][0]
        assert row['synthetic_company_id'] == company and row['inn'] is None
        assert row['action']['products'][0]['id'] == 'contract'
        assert client.get(f'{path}/{row["id"]}').status_code == 404
        assert client.get(f'{path}/{row["id"]}', params=query).json() == row
        assert client.get('/api/v1/radar/notifications').json()['unread'] == 0

        real_company = Company('7707083893', 'Компания пилота', '', (), '', '', True)
        entry = Event('pilot-one', 'other_business_event', 'Событие пилота', 'Срез пилота', 'Источник пилота',
                      'https://example.test/record', '2026-12-01', company=real_company)
        client.app.state.store.add(entry, notify=False)
        mixed = {'mode': 'mixed', 'limit': 1}
        first = client.get(path, params=mixed).json()
        assert first['total'] == 3 and first['items'][0]['id'] == 'pilot-one'
        next_page = client.get(path, params={**mixed, 'offset': 1}).json()
        archived = next_page['items'][0]
        assert archived['id'] == row['id']
        assert archived['source']['name'] == 'Архив наблюдений'
        assert archived['provenance'] == 'synthetic_dataset'
        assert client.get(f'{path}/{row["id"]}', params={'mode': 'mixed'}).json() == archived
        assert client.get(path, params={**mixed, 'query': 'пилота'}).json()['total'] == 1
        assert client.get(path).json()['total'] == 1
