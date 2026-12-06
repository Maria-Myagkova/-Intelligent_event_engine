
from dataclasses import replace
from datetime import datetime
import json
from threading import Event as ThreadEvent

import httpx
from fastapi.testclient import TestClient

from backend.app.ml.classifiers import industrial_purchase, news_kind
from backend.app.domain.models import Event, MSK
from backend.app.services.ingestion import Collector
from backend.app.workers.scheduler import Scheduler
from backend.app.main import create_app
from backend.app.integrations.sources import MATERIALS, contract_events, debt_elements, news_event, seed_companies
from backend.app.repositories.store import Store

def test_real_evidence_and_ranking(tmp_path):
    with TestClient(create_app(tmp_path, live=False, access_enabled=False)) as client:
        assert client.get("/health").json()["companies"] >= 6
        events = [*client.get("/api/v1/radar/events", params={"query": "Роботех"}).json()["items"],
                  *client.get("/api/v1/radar/events", params={"query": "Тесвел"}).json()["items"],
                  *client.get("/api/v1/radar/events", params={"query": "ТЕХНОРЭД"}).json()["items"]]
        cases = {event["event_type"]: event for event in events}
        plan = cases["investment_plan"]
        assert plan["inn"] == "5905062274" and plan["modality"] == "plan"
        assert plan["identity"]["status"] == "verified"
        if (datetime.now(MSK).date() - datetime.fromisoformat(plan["source"]["published_at"]).date()).days in range(121):
            assert plan["action"]["kind"] == "hypothesis"
            assert [item["id"] for item in plan["action"]["products"]] == ["development", "equipment"]
            assert "бюджет" in plan["action"]["products"][0]["condition"]
        commissioned = next(event for event in events if event["id"] == "news:1df727391f850ec00eee938c")
        if (datetime.now(MSK).date() - datetime.fromisoformat(commissioned["source"]["published_at"]).date()).days in range(181):
            assert commissioned["action"]["kind"] == "hypothesis"
            assert [item["id"] for item in commissioned["action"]["products"]] == ["salary", "business_card"]
        assert cases["product_registry"]["lane"] == "review"
        assert cases["contract_signed"]["action"] is None
        debt = next(event for event in events
                    if event["event_type"] == "tax_debt" and event["inn"] == "6311185330")
        appearance = cases["tax_debt_appeared"]
        assert appearance["inn"] == debt["inn"]
        assert len(appearance["evidence"]) == 2
        assert debt["period"] == "2026-11-01"
        assert debt["inn"] == "6311185330"
        assert "2 190 308,08" in debt["description"]
        assert client.get("/api/v1/radar/notifications").json()["unread"] == 0


def test_model_recommends_from_facts_and_rechecks_updated_events(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False, access_enabled=False)) as client:
        store = client.app.state.store
        company = seed_companies()["5905062274"]
        store.update_company(company)
        published = datetime.now(MSK).date().isoformat()
        tender = Event(
            "model-tender", "client_request", "Интегратор выиграл закупку конвейера",
            "До пятницы должен предоставить обеспечение исполнения. Сумма требуется в форме поручительства банка.",
            "Контрольный источник", "https://example.com/tender", published, company=company,
        )
        trade = replace(
            tender, key="model-trade", title="Первый платёж нерезиденту",
            description="Есть подписанный договор о ввозе узлов из Индии. Российскому импортёру нужно "
                        "перевести деньги нерезиденту и оформить документы валютного контроля.",
        )
        debt = replace(
            tender, key="model-debt", kind="tax_debt", title="Опубликована налоговая задолженность",
            description="ФНС опубликовала положительную задолженность на дату среза.",
        )
        assert all(store.add(event) for event in (tender, trade, debt))
        assert store.add(replace(trade, key="model-unverified", stage="review"))
        path = "/api/v1/radar/events"
        signals = {row["id"]: row for row in client.get(path, params={"signals": True}).json()["items"]}
        assert set(signals) == {"model-tender", "model-trade", "model-debt"}
        assert signals[tender.key]["event_type"] == signals[trade.key]["event_type"]
        assert signals[tender.key]["trigger_id"] is None
        guarantee = signals[tender.key]["action"]
        assert guarantee["kind"] == "offer"
        assert [p["id"] for p in guarantee["products"]] == ["guarantee"]
        assert "обеспечение исполнения" in guarantee["products"][0]["reason"]
        assert [p["id"] for p in signals[trade.key]["action"]["products"]] == ["ved"]
        assert signals[debt.key]["action"]["headline"] == "Сверить актуальный долг по ФНС"
        assert signals[debt.key]["action"]["products"] == []
        assert client.get(f"{path}/{tender.key}").json()["action"] == guarantee
        product_path = f"/api/v1/radar/companies/{company.inn}/products"
        portfolio = client.get(product_path).json()
        assert {item["id"] for item in portfolio["products"]} == {"guarantee", "ved"}
        assert portfolio["risk_checks"][0]["trigger_id"] == "T001"
        assert portfolio["forecast_status"] == "insufficient_data"

        assert store.add(replace(
            tender, description="До пятницы требовалось обеспечить исполнение. "
                                "Заказчик уже принял документ банка, вопрос закрыт.",
        ))
        assert client.get(f"{path}/{tender.key}").json()["action"] is None
        assert tender.key not in {row["id"] for row in client.get(path, params={"signals": True}).json()["items"]}
        assert [item["id"] for item in client.get(product_path).json()["products"]] == ["ved"]


def test_new_fns_release_to_notification_and_restart(tmp_path):
    fixture = json.loads((MATERIALS / "observations.json").read_text(encoding="utf8"))["debt"][0]
    with TestClient(create_app(tmp_path, live=False, access_enabled=False, seed=False)) as client:
        store = client.app.state.store
        companies = seed_companies()
        for company in companies.values():
            store.update_company(company)
        record = fixture["matches"][0]
        today = datetime.now(MSK).date().strftime("%d.%m.%Y")
        record["elements"][0]["attributes"]["ДатаДок"] = today
        event = next(debt_elements([record], companies, fixture["source_url"]))
        assert store.add(event)
        assert not store.add(event)
        inbox = client.get("/api/v1/radar/notifications").json()
        assert inbox["unread"] == 1
        notice = inbox["items"][0]
        assert notice["inn"] == "6311185330"
        assert client.get(f"/api/v1/radar/events/{notice['event_id']}").json()["action"]["kind"] == "risk"
        assert client.post("/api/v1/radar/notifications/read", params={"through": notice["id"]}).status_code == 200
    with TestClient(create_app(tmp_path, live=False, access_enabled=False, seed=False)) as client:
        assert client.get("/api/v1/radar/notifications").json()["unread"] == 0
        assert len(client.get("/api/v1/radar/notifications").json()["items"]) == 1

def test_active_status_and_contract_stage():
    companies = seed_companies()
    data = {"results": [{"title": "Роботизированный комплекс для сварки деталей", "contract_results": [{
        "reg_num": "test", "sign_date": datetime.now(MSK).date().isoformat(), "price": "1000000",
        "currency": "RUB", "eis_url": "https://zakupki.gov.ru/epz/contract/example",
        "status": "execution", "legal_entity_suppliers": [{"inn": "5036173648"}],
    }]}]}
    from backend.app.services.recommendations import recommend
    assert recommend(next(contract_events(data, companies)))["rule"]["id"] == "T052"
    data["results"][0]["contract_results"][0]["status"] = "terminated"
    assert recommend(next(contract_events(data, companies))) is None
    data["results"][0]["contract_results"][0]["legal_entity_suppliers"][0]["inn"] = "7449141049"
    data["results"][0]["contract_results"][0]["status"] = "execution"
    assert recommend(next(contract_events(data, companies))) is None

def test_text_and_noise():
    assert industrial_purchase("Роботизированная сварочная ячейка для производства металлоконструкций")
    assert not industrial_purchase("Поставка учебной ячейки промышленного робота для университета")
    assert not industrial_purchase("Поставка роботов мойщиков окон")
    assert news_kind("Компания представляет оборудование на выставке", "Компания приняла участие в конференции") == "other"
    assert news_kind("Проект здания завода получил положительное заключение", "Проектная документация") == "investment_plan"
    assert news_kind("Тесвел представил новый центр развития робототехники на заседании",
                     "На заседании обсуждались стратегия и развитие") == "other"


def test_ambiguous_company_moves_to_review(tmp_path):
    store = Store(tmp_path)
    event = news_event({
        "title": "Проект производственного корпуса Роботех и Тесвел получил положительное заключение",
        "body": "Проектная документация административно-производственного корпуса получила положительное заключение.",
        "source": "Тестовая публикация", "url": "https://example.org/shared-project",
        "published": datetime.now(MSK).date().isoformat(),
    }, seed_companies())
    assert event and store.add(event)
    assert store.event(event.key)["lane"] == "review"
    assert store.event(event.key)["action"] is None
    assert store.notifications()["unread"] == 0


def test_scheduler_retries_and_delivers_new_article(tmp_path):
    store = Store(tmp_path)
    for company in seed_companies().values():
        store.update_company(company)
    article = next(row for row in json.loads((MATERIALS / "observations.json").read_text(encoding="utf8"))["articles"]
                   if "положительное заключение" in row["title"].lower())
    article["published"] = datetime.now(MSK).date().isoformat()
    delivered = ThreadEvent()
    attempts = []

    def collect_article(http):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectError("Тестовый временный сбой")
        count = int(store.add(news_event(article, store.companies())))
        if len(attempts) >= 3:
            delivered.set()
        return count, None, None

    collector = Collector(store)
    collector.jobs = lambda: {"Тестовый источник": (3600, collect_article)}
    scheduler = Scheduler(collector, interval_override=1)
    scheduler.start()
    try:
        assert delivered.wait(timeout=10)
        inbox = store.notifications()
        assert inbox["unread"] == 1
        assert inbox["items"][0]["inn"] == "5905062274"
        action = store.event(inbox["items"][0]["event_id"])["action"]
        assert action["kind"] == "hypothesis"
        assert action["products"][0]["id"] == "development"
        assert inbox["items"][0]["signal"] == action["headline"]
    finally:
        scheduler.close()

def test_support_partial_is_not_a_success(tmp_path):
    with TestClient(create_app(tmp_path, live=False, access_enabled=False)) as client:
        store = client.app.state.store
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"rowCount": 23, "data": []}))
        with httpx.Client(transport=transport) as http:
            try:
                Collector(store).support(http)
            except ValueError as error:
                assert "неполную выборку" in str(error)
            else:
                raise AssertionError("Неполная выгрузка принята")
