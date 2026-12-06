"""Incremental, read-only collection from Telegram's public channel pages."""

from dataclasses import dataclass
from datetime import datetime
import json
import os
import re
from textwrap import shorten
from urllib.parse import parse_qs, urlsplit

from lxml import html

from .domain import Event, MSK
from .sources import MATERIALS, clean

CHANNEL = re.compile(r"[a-z][a-z0-9_]{3,31}")
NEWS_KIND = "telegram_news_review"
PUBLIC_NEWS_METHOD = "Отбор по теме из публичной веб-ленты"
ENTERTAINMENT_HEADLINE = re.compile(r"\b(?:спектакл\w*|танец|танцы|смешн\w*\s+видео)\b", re.I)
BUSINESS_SIGNALS = re.compile(
    r"\b(?:пилот\w*|испыт\w*|протестир\w*|внедр\w*|запуст\w*|запуска\w*|"
    r"разработал\w*|создал\w*|выпустил\w*|представил\w*|представля\w*|установил\w*|серийн\w*|"
    r"реализовал\w*\s+проект\w*|завершил\w*.{0,35}этап\w*\s+автоматизац\w*|"
    r"опубликовал\w*\s+(?:пакет|результат)\w*|"
    r"закуп\w*|тендер\w*|грант\w*|контракт\w*|соглашени\w*|"
    r"финансировани\w*|инвестиц\w*|субсиди\w*|сертифиц\w*|"
    r"поставил\w*|отгруз\w*|приобр[её]л\w*|огранич\w*\s+экспорт|"
    r"нов\w*\s+производственн\w*\s+площад\w*|"
    r"стендов\w*\s+проверк\w*|смогут\s+тушить)\b",
    re.I,
)
TOPICS = {
    "Ассистивные технологии": re.compile(
        r"\b(?:бионич|протез|экзоскелет|нейроинтерфейс)|\bbrain[- ]computer interface", re.I,
    ),
    "Машинное зрение": re.compile(
        r"\b(?:(?:машинн|техническ|компьютерн)\w*\s+зрени|(?:machine|computer) vision\b)", re.I,
    ),
    "Мобильные роботы и беспилотные системы": re.compile(
        r"\b(?:AMR|AGV|БПЛА|агродрон\w*)\b|\bбеспилотн\w*\s+"
        r"(?:авиационн|аппарат|систем|транспорт|доставк|платформ)|"
        r"\b(?:автономн\w*|мобильн\w*|складск\w*)\s+робот", re.I,
    ),
    "Промышленная автоматизация": re.compile(
        r"\b(?:АСУ[\s-]*ТП|ПЛК|SCADA|PLC)\b|\b(?:промавтоматизац|"
        r"программируем\w*\s+логическ\w*\s+контроллер|"
        r"(?:промышленн\w*|складск\w*)\s+автоматизац|автоматизац\w*\s+производств)", re.I,
    ),
    "Робототехника и автоматизация": re.compile(
        r"робот|\b(?:автоматизац|кобот|мехатроник|гуманоид|паллетизатор|"
        r"промышленн\w*\s+манипулятор|воплощ[её]нн\w*\s+ИИ)|"
        r"\b(?:ROS(?:[\s-]*[12])?|physical AI|cobots?)\b", re.I,
    ),
}
MAX_PAGES = 4


@dataclass(frozen=True)
class PublicPost:
    number: int
    published: datetime
    text: str


@dataclass(frozen=True)
class PublicPage:
    title: str
    posts: tuple[PublicPost, ...]
    next_after: int | None


def configured_channels():
    configured = os.getenv("MVP_TELEGRAM_PUBLIC_CHANNELS", "")
    values = [item.strip().removeprefix("@").casefold() for item in configured.split(",")]
    channels = [item for item in values if item and item != "all"]
    if "all" in values:
        catalog = json.loads((MATERIALS / "telegram_channels.json").read_text(encoding="utf-8"))
        channels = catalog + channels
    return tuple(dict.fromkeys(channels))


def source_name(channel):
    return f"Telegram · @{channel}"


def has_business_signal(title):
    return bool(BUSINESS_SIGNALS.search(title) and not ENTERTAINMENT_HEADLINE.search(title))


def by_class(node, element, name):
    return node.xpath(f"{element}[contains(concat(' ', normalize-space(@class), ' '), $class)]",
                      **{"class": f" {name} "})


def parse_page(content, channel):
    document = html.fromstring(content, parser=html.HTMLParser(encoding="utf-8", no_network=True))
    titles = by_class(document, "//div", "tgme_channel_info_header_title")
    if not titles:
        raise ValueError(f"Веб-лента Telegram @{channel} недоступна")
    title = clean(titles[0].text_content()) or f"@{channel}"
    posts = {}
    for node in document.xpath("//*[@data-post]"):
        username, _, number = node.get("data-post").casefold().partition("/")
        if username != channel or not number.isascii() or not number.isdecimal():
            continue
        times = node.xpath(".//time/@datetime")
        if not times:
            raise ValueError(f"В посте @{channel}/{number} не найдена дата")
        timestamp = datetime.fromisoformat(times[0])
        if timestamp.tzinfo is None:
            raise ValueError(f"Время поста @{channel}/{number} не содержит часовой пояс")
        captions = by_class(node, ".//div", "tgme_widget_message_text")
        text = ""
        if captions:
            for br in captions[0].xpath(".//br"):
                br.tail = "\n" + (br.tail or "")
            text = captions[0].text_content().strip()
        posts[int(number)] = PublicPost(int(number), timestamp, text)

    next_after = None
    for link in document.xpath("//a[@data-after]/@href"):
        url = urlsplit(link)
        value = parse_qs(url.query).get("after", [""])[0]
        if url.path.casefold() == f"/s/{channel}" and value.isascii() and value.isdecimal():
            next_after = int(value)
            break
    return PublicPage(title, tuple(posts[number] for number in sorted(posts)), next_after)


def make_event(channel, title, post, *, baseline=False):
    if not (topic := next((name for name, pattern in TOPICS.items() if pattern.search(post.text)), None)):
        return None
    # Preserve a short title from the public caption. Full captions are used only by the classifier.
    normalized = clean(post.text)
    if len(normalized) < 70:
        return None
    headline = shorten(clean(post.text.splitlines()[0]), width=min(110, len(normalized) - 12), placeholder="…")
    if not has_business_signal(headline):
        return None
    at = post.published.astimezone(MSK)
    return Event(
        key=f"telegram:public-{channel}:{post.number}",
        kind=NEWS_KIND, title=headline,
        description=f"Публикация канала «{title}» по теме «{topic}».",
        source=f"Telegram · {title}", url=f"https://t.me/{channel}/{post.number}",
        published=at.date().isoformat(), stage="review", scope="market", baseline=baseline,
        facts={"Тема": topic, "Точное время публикации по Москве": at.strftime("%d.%m.%Y %H:%M:%S")},
        method=PUBLIC_NEWS_METHOD,
    )


def sync_channel(http, store, channel):
    if not CHANNEL.fullmatch(channel):
        raise ValueError(f"Некорректное имя публичного канала: @{channel}")
    name = source_name(channel)
    version = store.source(name).get("version")
    checkpoint = int(version) if version is not None else None
    after = checkpoint
    count = 0
    for _ in range(MAX_PAGES):
        response = http.get(f"https://t.me/s/{channel}", params={"after": after} if after is not None else None,
                            follow_redirects=False)
        response.raise_for_status()
        page = parse_page(response.content, channel)
        fresh = [post for post in page.posts if after is None or post.number > after]
        for post in fresh:
            if event := make_event(channel, page.title, post, baseline=checkpoint is None):
                count += store.add(event, notify=False, replace_existing=False)
        if fresh:
            after = fresh[-1].number
        if checkpoint is None or page.next_after is None:
            return count, None, str(after) if after is not None else None
        if not fresh or page.next_after != after:
            raise ValueError(f"Веб-лента Telegram @{channel} вернула противоречивую позицию")
    return count, "В следующем опросе продолжится чтение очереди.", str(after)
