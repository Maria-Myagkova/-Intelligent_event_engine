import json
from datetime import datetime
from hashlib import sha256

from fastapi.testclient import TestClient
import pytest

from backend.app.api.routes import priority
from backend.app.domain.models import Event, MSK
from backend.app.main import create_app
from backend.app.integrations.sources import seed_companies
from scripts.prepare_scoring import prepare_scoring


@pytest.fixture(scope="module")
def compact_bundle(tmp_path_factory):
    bundle = tmp_path_factory.mktemp("compact-scoring") / "bundle"
    prepare_scoring(bundle)
    return bundle


@pytest.fixture
def configured_scoring(compact_bundle, tmp_path, monkeypatch):
    registry = tmp_path / "manual_triggers.json"
    monkeypatch.syspath_prepend(str(compact_bundle))
    monkeypatch.setenv("RADAR_SCORING_DIR", str(compact_bundle))
    monkeypatch.setenv("RADAR_TRIGGER_REGISTRY", str(registry))
    priority.load_scorer.cache_clear()
    yield compact_bundle, registry
    priority.load_scorer.cache_clear()


def example(bundle, name):
    return json.loads((bundle / "examples" / name).read_text(encoding="utf-8"))


def test_preview_reloads_registered_rule_without_refitting(configured_scoring, tmp_path):
    bundle, registry = configured_scoring
    model_path = bundle / "models" / "compact.joblib"
    checksum = sha256(model_path.read_bytes()).digest()
    root = "/api/v1/radar/priority"
    case = example(bundle, "manual_contract_case.json")
    with TestClient(create_app(tmp_path / "mvp", live=False, access_enabled=False, seed=False)) as client:
        before = client.post(f"{root}/preview", json=case).json()
        assert before["model_count"] == 4 and len(before["triggers"]) == 113
        assert before["priority"]["opportunity"]["score_1_100"] == 54

        model = priority.load_scorer(str(bundle))
        assert model.registry == registry
        assert model.add_trigger(example(bundle, "T114.json"))["added"]
        catalog = client.get(f"{root}/catalog").json()
        assert catalog["model_count"] == 4 and len(catalog["triggers"]) == 114
        edge = next(d for d in catalog["dependencies"] if d["id"] == "validation_to_orders")
        assert "T114" in edge["dependent"]

        result = client.post(f"{root}/preview", json=case).json()
        assert result["model_count"] == 4
        assert result["triggers"][-1]["status"] == "confirmed_fact"
        assert result["triggers"][-1]["score_1_100"] == 100
        assert result["priority"]["opportunity"]["score_1_100"] == 73
        assert result["decision"] == "check_financing_need"
        assert sha256(model_path.read_bytes()).digest() == checksum

        case["facts"][0]["available_at"] = "2026-10-13"
        late = client.post(f"{root}/preview", json=case).json()
        assert late["triggers"][-1]["status"] == "missing_source"
        assert late["priority"]["opportunity"]["score_1_100"] == 54
        assert client.get("/api/v1/radar/events").json()["total"] == 0


def test_manual_rule_uses_live_contract_and_keeps_source_evidence(configured_scoring, tmp_path):
    bundle, _ = configured_scoring
    priority.load_scorer(str(bundle)).add_trigger(example(bundle, "T114.json"))
    company = seed_companies()["6311185330"]
    today = datetime.now(MSK).date().isoformat()
    with TestClient(create_app(tmp_path / "mvp", live=False, access_enabled=False, seed=False)) as client:
        store = client.app.state.store
        store.update_company(company)
        store.add(Event("signed", "contract_signed", "Профильный контракт", "Поставка оборудования", "ЕИС",
                        "https://example.test/contract", today, today,
                        company=company, facts={"Роль": "Поставщик", "Цена контракта": "6 300 000,00 ₽"}),
                  notify=False)
        root = "/api/v1/radar"
        response = client.get(f"{root}/companies/{company.inn}/priority")
        assert response.status_code == 200
        result = response.json()
        assert result["triggers"][-1]["trigger_id"] == "T114"
        assert result["triggers"][-1]["status"] == "confirmed_fact"
        assert result["triggers"][-1]["opportunity_contribution"] == 0
        assert {(item["event_id"], item["trigger_id"]) for item in result["evidence"]} == {
            ("signed", "T052"), ("signed", "T114"),
        }
        coverage = client.get(f"{root}/priority/coverage").json()
        assert coverage["catalog_size"] == 114
        assert coverage["companies"][0]["covered_triggers"] == ["T052", "T114"]


def test_compact_replay_matches_archived_score(configured_scoring, tmp_path):
    with TestClient(create_app(tmp_path / "mvp", live=False, access_enabled=False, seed=False)) as client:
        base = "/api/v1/radar/priority/synthetic"
        listing = client.get(base, params={"cohort": "test", "limit": 1})
        assert listing.status_code == 200
        batch = listing.json()
        assert batch["dataset_size"] == 31100 and batch["archived_scores_count"] == 4800
        item = batch["items"][0]
        detail = client.get(f'{base}/{item["company_id"]}')
        assert detail.status_code == 200
        result = detail.json()
        assert result["model_count"] == 4
        assert len(result["triggers"]) == 113
        assert {t["forecast_model"] for t in result["triggers"]} == {"shared_lightgbm"}
        assert {route: row["score_1_100"] for route, row in result["priority"].items()} == item["archived_scores"]
        response = client.get(f'{base}/{item["company_id"]}/products')
        assert response.status_code == 200
        portfolio = response.json()
        assert portfolio["provenance"] == "synthetic_dataset"
        assert portfolio["as_of"] == result["as_of"]
        assert "simulated_outcomes" not in portfolio
        products = portfolio["products"]
        assert len(products) <= 3 and len(products) == len({row["id"] for row in products})
        assert all(row["model_score"] >= row["threshold"] for row in portfolio["forecasts"])


def test_demo_products_use_existing_model_without_changing_real_feed(configured_scoring, tmp_path):
    bundle, _ = configured_scoring
    model = bundle / 'models' / 'compact.joblib'
    checksum = sha256(model.read_bytes()).digest()
    base = '/api/v1/radar/priority/synthetic'
    with TestClient(create_app(tmp_path / 'public', live=False, seed=False)) as client:
        assert client.get(f'{base}/SYN-PSB-023045/products').status_code == 401
        assert client.post('/api/v1/access/demo').status_code == 200
        before = client.get('/api/v1/radar/events').json()
        real = client.get('/api/v1/radar/companies/5905062274/products').json()
        page = client.get(base, params={'cohort': 'test', 'limit': 25}).json()
        next_page = client.get(base, params={'cohort': 'test', 'limit': 25, 'offset': 25}).json()
        assert page['total'] == 4800 and len(page['items']) == 25
        assert not ({c['company_id'] for c in page['items']} & {c['company_id'] for c in next_page['items']})
        portfolio = client.get(f'{base}/SYN-PSB-023045/products').json()
        assert portfolio['provenance'] == 'synthetic_dataset'
        assert {p['id'] for p in portfolio['products']} == {'factoring', 'contract', 'working'}
        assert all(p['basis'] == 'forecast' for p in portfolio['products'])
        assert all(p['url'].startswith('https://www.psbank.ru/') for p in portfolio['products'])
        assert {f['trigger_id'] for f in portfolio['forecasts']} == {'T053', 'T103'}
        assert client.get(f'{base}/SYN-PSB-999999/products').status_code == 404
        assert client.get(f'{base}/SYN-PSB-023045').status_code == 403
        assert client.post(f'{base}/SYN-PSB-023045/products').status_code == 403
        assert client.get('/api/v1/radar/events').json() == before
        assert client.get('/api/v1/radar/companies/5905062274/products').json() == real
    assert sha256(model.read_bytes()).digest() == checksum
