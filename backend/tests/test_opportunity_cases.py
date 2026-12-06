from datetime import date

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services.ingestion import add_seeds
from backend.app.services.opportunity_cases import cases

AS_OF = date(2026, 12, 6)
TELEGRAM = {
    "telegram:public-russianroboticsclub:7497": (1, "ved"),
    "telegram:public-russianroboticsclub:7547": (2, "factoring"),
    "telegram:public-russianroboticsclub:7474": (3, "working"),
    "telegram:public-russianroboticsclub:7466": (3, "line"),
}


def test_seeded_opportunities_recommend_products_and_preserve_sources(tmp_path):
    with TestClient(create_app(tmp_path, live=False, access_enabled=False)) as client:
        store = client.app.state.store
        add_seeds(store)  # Restarting with an existing database leaves one card per case.
        cards = [card for card in store.events(signals=True, today=AS_OF) if card["id"] in cases()]
        assert len(cards) == 17
        assert sum(card["demo_case"] for card in cards) == 7
        assert len({product["id"] for card in cards for product in card["action"]["products"]}) == 16

        for card in cards:
            assert card["action"]["kind"] == "hypothesis"
            assert all(product["condition"] and product["url"].startswith("https://www.psbank.ru/")
                       for product in card["action"]["products"])
            if card["id"] in TELEGRAM:
                order, product_id = TELEGRAM[card["id"]]
                assert card["opportunity_order"] == order
                assert card["modality"] == "fact"
                assert card["source"]["url"] == f"https://t.me/RussianRoboticsClub/{card['id'].rsplit(':', 1)[1]}"
                assert [product["id"] for product in card["action"]["products"]] == [product_id]
        assert client.get("/api/v1/radar/notifications").json()["unread"] == 0


def test_training_case_is_labeled_and_excluded_from_company_evidence(tmp_path):
    with TestClient(create_app(tmp_path, live=False, access_enabled=False)) as client:
        key = "demo-opportunity:readypack-overdraft"
        entry = client.get(f"/api/v1/radar/events/{key}").json()
        assert entry["demo_case"]
        assert entry["description"].startswith("Предположим")
        assert entry["source"]["url"].startswith("https://rmsp-pp.nalog.ru")
        assert key not in {item["id"] for item in entry["company_history"]}
        assert client.post(f"/api/v1/radar/company-checks/{key}").status_code == 409

        company_path = f"/api/v1/radar/companies/{entry['inn']}"
        assert key not in {item["id"] for item in client.get(f"{company_path}/history").json()["items"]}
        portfolio = client.get(f"{company_path}/products").json()
        assert key not in {item["event_id"] for item in portfolio["products"] + portfolio["observations"]}
