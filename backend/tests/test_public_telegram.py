import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.mvp.ingestion import Collector
from backend.mvp.main import create_app
from backend.mvp.public_telegram import configured_channels, source_name, sync_channel
from backend.mvp.sources import MATERIALS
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


@pytest.mark.parametrize("configured", [None, "", "all"])
def test_full_catalog_is_registered_with_source_status(tmp_path, monkeypatch, configured):
    if configured is None:
        monkeypatch.delenv("MVP_TELEGRAM_PUBLIC_CHANNELS", raising=False)
    else:
        monkeypatch.setenv("MVP_TELEGRAM_PUBLIC_CHANNELS", configured)
    catalog = json.loads((MATERIALS / "telegram_channels.json").read_text(encoding="utf-8"))
    expected = {source_name(channel) for channel in catalog}

    app = create_app(tmp_path, live=False, seed=False, access_enabled=False)
    with TestClient(app) as client:
        response = client.get("/api/v1/radar/sources")
        assert response.status_code == 200
        statuses = {
            item["id"]: item["status"]
            for item in response.json()["items"]
            if item["id"].startswith("Telegram · ")
        }
        assert statuses == dict.fromkeys(expected, "waiting")
        assert all(app.state.scheduler.jobs[name][0] == 300 for name in expected)
    assert len(expected) == len(catalog) > 2
    assert {source_name("russianroboticsclub"), source_name("skolkovolive")} <= expected


def test_catalog_can_be_disabled_or_replaced(monkeypatch):
    monkeypatch.setenv("MVP_TELEGRAM_PUBLIC_CHANNELS", "off")
    assert configured_channels() == ()
    monkeypatch.setenv("MVP_TELEGRAM_PUBLIC_CHANNELS", "@SkolkovoLive, skolkovolive")
    assert configured_channels() == ("skolkovolive",)


def test_scheduled_collection_keeps_verified_card_and_adds_review(tmp_path, monkeypatch):
    monkeypatch.setenv("MVP_TELEGRAM_PUBLIC_CHANNELS", "@RussianRoboticsClub,russianroboticsclub")
    channel = "russianroboticsclub"
    seed_id = f"telegram:public-{channel}:7548"
    new_id = f"telegram:public-{channel}:7549"
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, text=page((7548, INDUSTRY), (7549, INDUSTRY), channel=channel),
    ))

    app = create_app(tmp_path, live=False, access_enabled=False)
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
