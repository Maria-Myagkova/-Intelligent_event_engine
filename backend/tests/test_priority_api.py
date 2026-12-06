from datetime import datetime
import json

from fastapi.testclient import TestClient

from backend.app.api.routes import priority
from backend.app.domain.models import Event, MSK
from backend.app.main import create_app
from backend.app.integrations.sources import debt_appearances, seed_companies


def test_company_scoring_requires_matching_evidence(tmp_path, monkeypatch):
    today = datetime.now(MSK).date().isoformat()
    company = seed_companies()["6311185330"]
    other = seed_companies()["9810000848"]
    monkeypatch.setenv("RADAR_SCORING_DIR", str(tmp_path))
    submitted = []

    def score(case, directory, provenance):
        submitted.append(case)
        return {"priority": {}, "provenance": provenance}

    monkeypatch.setattr(priority, "calculate", score)
    with TestClient(create_app(tmp_path, live=False, access_enabled=False, seed=False)) as client:
        store = client.app.state.store
        store.update_company(company)
        store.update_company(other)

        def add(kind, key, *, stage="fact", owner=company, published=today):
            store.add(Event(key, kind, key, key, "Источник", "https://example.test/" + key,
                            published, published, stage=stage, company=owner), notify=False)

        add("tax_debt", "single-fns-release")
        add("investment_plan", "not-an-opened-site")
        add("contract_signed", "confirmed")
        add("contract_signed", "pending", stage="review")
        add("tax_debt_change", "positive-comparison")
        add("grant_support", "future-grant", published="2100-01-01")
        add("grant_support", "other-company-grant", owner=other)
        response = client.get(f"/api/v1/radar/companies/{company.inn}/priority")
        assert response.status_code == 200
        assert {observation.trigger_id for observation in submitted[0].observations} == {"T002", "T052"}
        assert {row["event_id"] for row in response.json()["evidence"]} == {"confirmed", "positive-comparison"}
        coverage = client.get("/api/v1/radar/priority/coverage").json()
        assert coverage["catalog_size"] == 113
        assert {row["inn"]: row["covered_triggers"] for row in coverage["companies"]} == {
            company.inn: ["T002", "T052"], other.inn: ["T096"],
        }


def test_appearance_requires_complete_targeted_search():
    company = seed_companies()["6311185330"]
    before = {"source_as_of": "2026-10-01", "source_url": "https://example.test/oct",
              "scanned_inns": [company.inn], "xml_files": 4, "matches": []}
    after = {"source_as_of": "2026-11-01", "published_at": "2026-11-25",
             "scanned_inns": [company.inn], "xml_files": 5}
    balance = Event("debt", "tax_debt", "", "", "ФНС", "https://example.test/nov", "2026-11-25",
                    "2026-11-01", company=company, facts={"Сумма на дату среза": "100 ₽"})
    result = list(debt_appearances(before, after, [balance]))
    assert len(result) == 1 and result[0].kind == "tax_debt_appeared"
    assert result[0].evidence[0]["url"] == before["source_url"]
    assert not list(debt_appearances({**before, "scanned_inns": []}, after, [balance]))
    assert not list(debt_appearances({**before, "matches": [{"inn": company.inn}]}, after, [balance]))


def test_demo_is_separate_from_real_feed(tmp_path, monkeypatch):
    today = datetime.now(MSK).date().isoformat()
    (tmp_path / "examples").mkdir()
    (tmp_path / "examples" / "demo_cases.json").write_text(json.dumps([{
        "scenario": "Синтетическое демо", "input": {"company_id": "DEMO", "as_of": today},
    }]), encoding="utf-8")
    monkeypatch.setenv("RADAR_SCORING_DIR", str(tmp_path))
    monkeypatch.setattr(priority, "calculate", lambda case, directory, provenance: {"provenance": provenance})
    with TestClient(create_app(tmp_path, live=False, access_enabled=False, seed=False)) as client:
        assert client.get("/api/v1/radar/priority/demos").json()[0]["id"] == 0
        assert client.get("/api/v1/radar/priority/demos/0").json()["provenance"] == "synthetic_demo"
        assert client.get("/api/v1/radar/events").json()["total"] == 0
        assert client.get("/api/v1/radar/notifications").json()["unread"] == 0
