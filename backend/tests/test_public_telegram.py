from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.mvp.domain import Company, Event, MSK
from backend.mvp.ingestion import Collector
from backend.mvp.main import create_app
from backend.mvp.public_telegram import NEWS_KIND, PUBLIC_NEWS_METHOD, source_name, sync_channel
from backend.mvp.store import Store


CHANNEL = "robotics_news"
INDUSTRY = "На производстве запустили нового робота для сортировки изделий. Контрольные испытания завершены."
OFFTOPIC = "В городском парке открывается цветочная выставка. В программе музыка и прогулки."


def page(*posts, after=None, channel="Robotics_News"):
    rows = "".join(
        f'<div data-post="{channel}/{number}">'
        f'<div class="tgme_widget_message_text">{caption}</div>'
        '<time datetime="2026-12-05T05:10:00+00:00"></time></div>'
        for number, caption in posts
    )
    link = f'<a data-after="{after}" href="/s/{channel}?after={after}"></a>' if after else ""
    return f'<div class="tgme_channel_info_header_title">Новости</div>{rows}{link}'


def test_public_feed_handles_pagination_and_replay(tmp_path):
    store = Store(tmp_path)
    source = source_name(CHANNEL)
    responses = {
        None: page((10, INDUSTRY), (12, OFFTOPIC)),
        "12": page((12, OFFTOPIC), (13, INDUSTRY), after=13),
        "13": page((14, INDUSTRY)),
        "14": page((14, INDUSTRY)),
    }
    requests = []

    def handle(request):
        assert request.url.host == "t.me" and request.url.path == "/s/robotics_news"
        assert not request.headers.get("authorization")
        cursor = request.url.params.get("after")
        requests.append(cursor)
        return httpx.Response(200, text=responses[cursor])

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        for expected in [(1, None, "12"), (2, None, "14"), (0, None, "14")]:
            result = sync_channel(http, store, CHANNEL)
            assert result == expected
            count, detail, cursor = result
            store.set_source(source, "ok", count, detail, cursor)

    assert requests == [None, "12", "13", "14"]
    cards = store.events(kind="telegram_news_review")
    assert {card["id"] for card in cards} == {f"telegram:public-{CHANNEL}:{i}" for i in (10, 13, 14)}
    assert all(card["description"] != INDUSTRY and card["source"]["url"].startswith("https://t.me/") for card in cards)
    with store.connection() as db:
        assert INDUSTRY not in "\n".join(db.iterdump())


def test_public_feed_rejects_non_channel_response(tmp_path):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text="<h1>Log in</h1>"))
    store = Store(tmp_path)
    with httpx.Client(transport=transport) as http:
        with pytest.raises(ValueError, match="веб-лента|Веб-лента"):
            sync_channel(http, store, CHANNEL)
    assert not store.events()


def test_scheduled_collection_keeps_verified_card_and_adds_review(tmp_path, monkeypatch):
    monkeypatch.setenv("MVP_TELEGRAM_PUBLIC_CHANNELS", "@RussianRoboticsClub,russianroboticsclub")
    channel = "russianroboticsclub"
    seed_id = f"telegram:public-{channel}:7548"
    new_id = f"telegram:public-{channel}:7549"
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, text=page((7548, INDUSTRY), (7549, INDUSTRY), channel=channel),
    ))

    app = create_app(tmp_path, live=False)
    with TestClient(app) as client, httpx.Client(transport=transport) as http:
        seed = client.get(f"/api/v1/radar/events/{seed_id}").json()
        assert seed["source"]["url"].endswith("/7548")
        interval, collect = Collector(app.state.store).jobs()[source_name(channel)]
        assert interval == 300
        assert collect(http) == (1, None, "7549")

        assert client.get(f"/api/v1/radar/events/{seed_id}").json() == seed
        post = client.get(f"/api/v1/radar/events/{new_id}").json()
        assert post["lane"] == "market"
        assert post["modality"] == "review"
        assert post["source"]["url"] == f"https://t.me/{channel}/7549"
        assert post["action"] is None


def test_news_context_for_existing_publications(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False)) as client:
        store = client.app.state.store
        company = Company("1234567890", "ООО «Мехатрон»", "Интегратор", ("Мехатрон",),
                          "https://example.com", "https://example.com/registry", True)
        store.update_company(company)
        store.update_company(Company("1234567891", "ООО «Промцентр»", "Интегратор", ("Промцентр",),
                                     "https://example.com/other", "https://example.com/registry", True))
        for number, title in enumerate(("Мехатрон внедрил машинное зрение",
                                        "Мехатрон и Промцентр выступили на выставке",
                                        "Регулятор обновил правила роботизации")):
            store.add(Event(f"telegram:test:{number}", NEWS_KIND, title, "Контекст публикации",
                            "Telegram · Машинное зрение", f"https://t.me/robotics_news/{number}", "2026-12-05",
                            stage="review", scope="market"), notify=False)
        store.add(Event("registry:event", "contract_signed", "Подписан контракт", "Поставка оборудования",
                        "Реестр", "https://example.com/event", datetime.now(MSK).date().isoformat(),
                        company=company, facts={"Роль": "Поставщик"}), notify=False)

        news = client.get("/api/v1/radar/news", params={"inn": company.inn, "query": "зрение"}).json()
        assert news["total"] == 1
        item = news["items"][0]
        assert item["subject"] == company.name and item["lane"] == "review" and item["action"] is None
        assert client.get(f"/api/v1/radar/events/{item['id']}").json()["inn"] == company.inn
        portfolio = client.get(f"/api/v1/radar/companies/{item['inn']}/products").json()
        assert [(product["id"], product["event_id"]) for product in portfolio["products"]] == [
            ("contract", "registry:event"),
        ]
        assert client.get("/api/v1/radar/news", params={"scope": "market"}).json()["total"] == 2
        events = client.get("/api/v1/radar/events", params={"exclude_news": True}).json()
        assert [item["id"] for item in events["items"]] == ["registry:event"]


def test_digest_groups_reposts_before_search_and_pagination(tmp_path):
    with TestClient(create_app(tmp_path, live=False, seed=False)) as client:
        store = client.app.state.store
        rows = [
            ("🚨 Завод запустил робота.", "Канал отрасли", "2026-12-05"),
            ("«Завод запустил робота»", "Другой канал", "2026-12-04"),
            ("Завод запустил робота", "Архив", "2026-10-04"),
            ("Вечерний танец робота", "Развлечения", "2026-12-05"),
        ]
        for index, (title, name, day) in enumerate(rows):
            store.add(Event(f"telegram:test:{index}", NEWS_KIND, title, "Контекст", name,
                            f"https://t.me/robotics_news/{index}", day, stage="review",
                            scope="market", method=PUBLIC_NEWS_METHOD), notify=False)
        endpoint = "/api/v1/radar/news"
        result = client.get(endpoint, params={"limit": 1}).json()
        assert result["total"] == 2
        assert [source["name"] for source in result["items"][0]["related_sources"]] == ["Другой канал"]
        assert client.get(endpoint, params={"query": "другой канал"}).json()["total"] == 1
        assert client.get(endpoint, params={"query": "танец"}).json()["total"] == 0
        assert client.get("/api/v1/radar/events/telegram:test:1").status_code == 200
