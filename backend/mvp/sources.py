
"""Readers for public sources. Each event keeps its original date, stage and evidence."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zipfile import ZipFile
import json
import re

from defusedxml import ElementTree as ET
from lxml import html

from .classifiers import bankruptcy_stage, industrial_purchase, news_kind
from .domain import Company, Event, MSK, iso_day, rub, signature

MATERIALS = Path(__file__).with_name("fixtures")
FNS_MSP = "https://rmsp.nalog.ru/search-proc.json"
FNS_SUPPORT = "https://rmsp-pp.nalog.ru/search-proc.json"
DEBT_PASSPORT = "https://www.nalog.gov.ru/opendata/7707329152-debtam/"
TENDERS = "https://sprosradar.ru/api/tenders"
CATEGORIES = {1: "Микропредприятие", 2: "Малое предприятие", 3: "Среднее предприятие"}
CRP = "https://crp.gov.ru"
NEWS_SOURCES = [
    ("ЦРБП", CRP + "/news/", "/news/"),
    ("ФРП", "https://frprf.ru/press-tsentr/novosti/", "/press-tsentr/novosti/"),
    ("ФСИ", "https://fasie.ru/press/fund/", "/press/fund/"),
    ("Тесвел", "https://teswel.ru/news/", "/news/"),
    ("Роботех", "https://robotech.digital/articles/", "/articles/"),
    ("ТЕХНОРЭД", "https://technored.ru/news/", "/news/"),
]
RSS_SOURCES = [
    ("РБК", "https://rssexport.rbc.ru/rbcnews/news/30/full.rss"),
    ("ТАСС", "https://tass.ru/rss/v2.xml"),
    ("Интерфакс", "https://www.interfax.ru/rss.asp"),
    ("CNews", "https://www.cnews.ru/inc/rss/news.xml"),
]
PROGRAMS = [
    CRP + "/news/startoval-dopolnitelnyy-otbor-na-kompensatsiyu-zatrat-na-robotizatsiyu-proizvodstva/",
]
MONTHS = dict(zip("января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), range(1, 13)))
MARKET_TERMS = re.compile(r"роботизац|робототехник|промышленн\w+\s+робот", re.I)
CORPUS = json.loads((MATERIALS / "companies.json").read_text(encoding="utf8"))
BY_INN = {entry["inn"]: entry for entry in CORPUS}

def date_in_text(text):
    iso = re.search(r"\b\d{2}\.\d{2}\.20\d{2}\b", text)
    words = re.search(r"\b(\d{1,2}) (" + "|".join(MONTHS) + r") (20\d{2})\b", text.casefold())
    candidate = iso.group() if iso else f"{int(words[1]):02}.{MONTHS[words[2]]:02}.{words[3]}" if words else None
    return iso_day(candidate)

def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()

def parse_profile(seed, row, date=None):
    if row.get("inn") != seed["inn"]:
        raise ValueError("ИНН записи ФНС не совпал")
    return Company(seed["inn"], seed["name"], seed["role"], tuple(seed["aliases"]), seed["identity_url"],
                   f"{FNS_MSP}?query={seed['inn']}&mode=quick", row.get("is_active") == 1,
                   CATEGORIES.get(row.get("category")), row.get("okved1"), date)

def seed_companies():
    return {c["inn"]: parse_profile(c, c["registry"], c.get("as_of")) for c in CORPUS}

def live_profile(http, seed):
    response = http.get(FNS_MSP, params={"query": seed["inn"], "mode": "quick"})
    response.raise_for_status()
    body = response.json()
    row = next((item for item in body["data"] if item.get("inn") == seed["inn"]), None)
    if row is None:
        row = {"inn": seed["inn"], "is_active": 0}
    return parse_profile(seed, row, iso_day(body.get("dtQueryEnd")))

def support_events(data, company):
    for item in data:
        if item.get("subject_inn") != company.inn or not item.get("support_regnum"):
            continue
        published = iso_day(item.get("dt_create"))
        occurred = iso_day(item.get("dt_support_begin"))
        if not published or not occurred:
            continue
        kind = "grant_support" if item.get("support_kind_code") == "0103" else "support_observed"
        label = item.get("support_kind_value", "Запись о поддержке")
        facts = {"Вид поддержки": label, "Номер записи": item["support_regnum"],
                 "Организация": item.get("provider_organization")}
        amount = item.get("support_value_1")
        if amount is not None:
            facts["Размер по записи"] = rub(amount)
        yield Event(
            "support:" + str(item["support_regnum"]), kind, label,
            f"ФНС опубликовала запись о поддержке компании {company.name}. Вид поддержки — {label.lower()}.",
            "ФНС · Получатели поддержки", f"{FNS_SUPPORT}?query={company.inn}&mode=quick&pageSize=100",
            published, occurred, company=company, facts=facts,
            notes=["Условия проекта и потребность в дополнительном финансировании нужно подтвердить отдельно."] if kind == "grant_support" else [],
        )

def read_support(http, company):
    response = http.get(FNS_SUPPORT, params={"query": company.inn, "mode": "quick", "pageSize": 100})
    response.raise_for_status()
    data = response.json()
    if data["rowCount"] != len(data.get("data", [])):
        raise ValueError("Реестр поддержки вернул неполную выборку")
    return list(support_events(data.get("data", []), company))

def debt_elements(data, companies, url):
    for record in data:
        company = companies.get(record["inn"])
        if not company:
            continue
        elements = record["elements"]
        root = elements[0]["attributes"]
        as_of = iso_day(root.get("ДатаСост"))
        published = iso_day(root.get("ДатаДок"))
        if not as_of or not published:
            continue
        amounts = {}
        for node in elements:
            if node["tag"] != "СведНедоим":
                continue
            fields = node["attributes"]
            try:
                amount = Decimal(fields["ОбщСумНедоим"])
            except (KeyError, InvalidOperation):
                continue
            name = fields.get("НаимНалог", "Прочая задолженность")
            amounts[name] = amounts.get(name, Decimal(0)) + amount
        total = sum(amounts.values(), Decimal(0))
        if total <= 0:
            continue
        facts = {"Сумма на дату среза": rub(total), "total_amount": str(total),
                 **{name: rub(value) for name, value in amounts.items() if value}}
        yield Event(
            f"debt:{company.inn}:{as_of}", "tax_debt", "Опубликована налоговая задолженность",
            f"В выпуске ФНС опубликована задолженность {rub(total)} на {datetime.fromisoformat(as_of):%d.%m.%Y}.",
            "ФНС · Задолженность", url, published, as_of, company=company, facts=facts,
            evidence=[{"quote": f"Запись ФНС по ИНН {company.inn}", "url": url, "locator": {
                "xml_file": record["source_member"], "record_id": root.get("ИдДок", ""),
            }}],
            notes=["Данные относятся к дате среза. Текущий остаток может отличаться."],
        )

def debt_changes(previous, current):
    by_inn = {e.company.inn: e for e in previous if e.company}
    for event in current:
        other = by_inn.get(event.company.inn)
        if not other or not other.occurred or not event.occurred or other.occurred >= event.occurred:
            continue
        before = Decimal(other.facts["total_amount"])
        after = Decimal(event.facts["total_amount"])
        if before <= 0 or after <= before:
            continue
        yield Event(
            f"debt-rise:{event.company.inn}:{event.occurred}", "tax_debt_change",
            "Выросла опубликованная налоговая задолженность",
            f"В сопоставимых выпусках ФНС сумма выросла с {rub(before)} до {rub(after)}.",
            event.source, event.url, event.published, event.occurred, company=event.company,
            facts={"Предыдущий срез": other.occurred, "Изменение": rub(after - before), "Сумма на дату среза": rub(after)},
            evidence=other.evidence + event.evidence, notes=list(event.notes),
        )

def debt_appearances(previous, current, events):
    previous_date = previous.get("source_as_of")
    current_date = current.get("source_as_of")
    if (not previous_date or not current_date or previous_date >= current_date
            or not previous.get("xml_files") or not current.get("xml_files")):
        return
    previous_inns = {row["inn"] for row in previous["matches"]}
    covered = set(previous.get("scanned_inns", ())) & set(current.get("scanned_inns", ()))
    for event in events:
        if (event.company.inn not in covered or event.company.inn in previous_inns
                or event.occurred != current_date or event.published != current.get("published_at")):
            continue
        yield Event(
            f"debt-appeared:{event.company.inn}:{current_date}", "tax_debt_appeared",
            "Задолженность появилась в публикации ФНС",
            "ИНН найден в новом выпуске. В предыдущем полном выпуске запись по этому ИНН не найдена.",
            event.source, event.url, event.published, event.occurred, company=event.company,
            facts={"Предыдущий срез": previous_date,
                   "Сумма на дату среза": event.facts["Сумма на дату среза"]},
            evidence=event.evidence + [{"quote": f"Предыдущий выпуск на {previous_date} проверен по ИНН",
                                        "url": previous["source_url"]}],
            notes=["Дата первого появления в выпуске не устанавливает дату возникновения долга."],
        )


def extract_debt(archive, companies):
    matches = []
    with ZipFile(archive) as zipped:
        for item in zipped.infolist():
            if not item.filename.lower().endswith(".xml"):
                continue
            if item.file_size > 20_000_000:
                raise ValueError("Неожиданный размер файла внутри выпуска ФНС")
            with zipped.open(item) as stream:
                tree = ET.parse(stream)
            for doc in tree.getroot().iter("Документ"):
                company = doc.find("СведНП")
                if company is None or company.get("ИННЮЛ") not in companies:
                    continue
                matches.append({
                    "inn": company.get("ИННЮЛ"), "source_member": item.filename,
                    "elements": [{"tag": node.tag, "attributes": node.attrib} for node in doc.iter()],
                })
    return matches

def debt_release(http):
    response = http.get(DEBT_PASSPORT)
    response.raise_for_status()
    for link in html.fromstring(response.content).xpath("//a/@href"):
        if re.fullmatch(r"https://file\.nalog\.ru/opendata/7707329152-debtam/data-\d+-structure-\d+\.zip", link):
            return link
    raise ValueError("В паспорте ФНС не найден актуальный выпуск")

def read_debt(http, companies, url, folder):
    final = folder / ("debt-" + Path(urlsplit(url).path).name)
    partial = final.with_suffix(".partial")
    if not final.exists():
        with http.stream("GET", url) as response:
            response.raise_for_status()
            with partial.open("wb") as output:
                for chunk in response.iter_bytes(1024 * 1024):
                    output.write(chunk)
                    if output.tell() > 300_000_000:
                        raise ValueError("Размер выпуска ФНС превысил лимит пилота")
        # Validate the completed download before publishing it to the cache.
        with ZipFile(partial) as zipped:
            if not zipped.namelist():
                raise ValueError("Пустой архив ФНС")
        partial.replace(final)
    return list(debt_elements(extract_debt(final, companies), companies, url))

def related_companies(text, companies):
    # Match words with inflections outside the quoted name only. "Роботех" cannot match "роботехника".
    text = " " + clean(text).casefold().replace("ё", "е") + " "
    matches = []
    for company in companies.values():
        for alias in company.aliases:
            pattern = r"(?<![\w-])" + re.escape(alias.casefold().replace("ё", "е")) + r"(?![\w-])"
            if re.search(pattern, text):
                matches.append(company)
                break
    return matches

def article_body(tree):
    for selector in ("//article", "//*[@itemprop='articleBody']", "//main", "//*[contains(@class, 'news-detail')]"):
        nodes = tree.xpath(selector)
        if not nodes:
            continue
        parts = [clean(" ".join(p.itertext())) for node in nodes for p in node.xpath(".//p")]
        paragraphs = [part for part in parts if len(part) > 35]
        if paragraphs:
            return "\n".join(paragraphs)[:15000]
        fallback = clean(" ".join(nodes[0].xpath(".//text()[not(ancestor::script or ancestor::style)]")))
        if len(fallback) > 80:
            return fallback[:15000]
    return "\n".join(clean(" ".join(p.itertext())) for p in tree.xpath("//p") if len(p.text_content()) > 65)[:15000]

def article_record(http, name, url):
    response = http.get(url)
    response.raise_for_status()
    tree = html.fromstring(response.content)
    headings = tree.xpath("//h1")
    if not headings:
        return None
    title = clean(headings[0].text_content())
    date_candidates = tree.xpath(
        "//meta[@property='article:published_time' or @itemprop='datePublished']/@content | "
        "//time/@datetime | //*[contains(@class, 'date')]/text()"
    )
    published = next((d for text in date_candidates if (d := iso_day(clean(text)) or date_in_text(clean(text)))), None)
    if not published:
        main = headings[0].getparent()
        preceding = headings[0].xpath("preceding-sibling::*[position() <= 3]")
        following = headings[0].xpath("following::*[self::div or self::span or self::p][position() <= 10]")
        nearby = [clean(node.text_content()) for node in preceding + following if len(clean(node.text_content())) <= 65]
        published = next((d for text in nearby if (d := date_in_text(text))), None)
        if not published and main is not None:
            published = date_in_text(clean(main.text_content())[:8000])
    body = article_body(tree)
    if len(body) < 70:
        description = tree.xpath("//meta[@property='og:description' or @name='description']/@content")
        body = next((clean(text) for text in description if len(clean(text)) > 70), body)
    if not title or len(body) < 70 or not published:
        return None
    return {"source": name, "url": url, "title": title, "published": published, "body": body}

def discover_articles(http, url, prefix):
    response = http.get(url)
    response.raise_for_status()
    host = urlsplit(str(response.url)).hostname
    found = {}
    for node in html.fromstring(response.content).xpath("//a[@href]"):
        text = clean(node.text_content())
        link = urlsplit(urljoin(str(response.url), node.get("href")))
        path = link.path.rstrip("/")
        if (link.scheme == "https" and link.hostname == host and path.startswith(prefix)
                and path != prefix.rstrip("/") and "." not in path.rsplit("/", 1)[-1]
                and len(path.rsplit("/", 1)[-1]) > 8 and (len(text) >= 12 or text == "Читать")):
            found[link._replace(query="", fragment="").geturl()] = text
    if not found:
        raise ValueError("В ленте не найдены ссылки на публикации")
    return list(found.items())

def news_event(record, companies):
    title, body = record["title"], record["body"]
    combined = f"{title}\n{body}"
    matched = related_companies(title, companies)
    if not matched:
        publisher = next((c for c in companies.values() if c.name == record["source"]), None)
        if publisher:
            matched = [publisher]
        else:
            matched = related_companies(combined[:1500], companies)
    kind = news_kind(title, body)
    company = matched[0] if len(matched) == 1 else None
    ambiguous = len(matched) > 1 and kind != "support_program"
    if not matched and kind != "support_program":
        return None
    # Generic business content never becomes a company event merely because it is on its own site.
    if kind == "other":
        return None
    if kind == "support_program" and not company and not MARKET_TERMS.search(combined):
        return None
    stage = "plan" if kind == "investment_plan" else "fact"
    scope = "market" if kind == "support_program" else "company"
    notes, facts = [], {}
    if scope == "market":
        notes.append("Проверьте адресата программы и период приёма заявок в первоисточнике.")
    if kind == "investment_plan":
        project_evidence = bool(re.search(r"положительное заключение|прош[её]л.{0,20}экспертиз", combined, re.I)
                                and re.search(r"производственн\w+ (?:корпус|здани|площадк)|корпус.{0,30}производств", combined, re.I))
        facts["project_evidence"] = project_evidence
        facts["Стадия проекта"] = "Проект получил заключение экспертизы" if project_evidence else "Объявлены планы"
    if kind == "expansion":
        facts["Стадия"] = "Запуск или расширение мощности"
        if re.search(r"(?:участии|с использованием|за сч[её]т|в виде).{0,30}(?:займ|финансирован)|предоставил.{0,25}за[её]м", combined, re.I):
            notes.append("В источнике указано уже привлечённое финансирование. Новый кредит по этому этапу не предлагается.")
    if kind == "product_registry":
        stage = "review"
        notes.append("Компания сообщила о включении продукции. Для T062 требуется сверка номера записи, модели и срока действия в ГИСП.")
    if kind == "deployment":
        notes.append("Публикация о внедрении не подтверждает новый заказ или потребность в кредите.")
    if kind == "support_awarded":
        notes.append("Одобрение, подписание соглашения и перечисление средств — отдельные стадии.")
    if kind.endswith("_review"):
        stage = "review"
        notes.append("Требуется официальный документ с ролью компании и стадией дела.")
    if kind == "bankruptcy_review":
        facts["Предполагаемая стадия"] = bankruptcy_stage(combined[:1200])
    if ambiguous:
        stage = "review"
        facts["Упомянутые компании"] = ", ".join(f"{item.name} (ИНН {item.inn})" for item in matched)
        notes.append("В источнике названы несколько участников. Уточните роль каждого перед привязкой к ИНН.")
    if kind != "investment_plan" and kind != "support_program" and company and not company.active:
        stage = "review"
    evidence = [{"quote": title, "url": record["url"]}]
    if source_excerpt := record.get("excerpt"):
        evidence.append({"quote": source_excerpt, "url": record["url"]})
    method = ("TF-IDF → линейный SVM → логистическая регрессия"
              if kind == "bankruptcy_review" else "TF-IDF и логистическая регрессия + проверка фактов")
    return Event("news:" + signature(record["url"].rstrip("/"))[:24], kind, title,
                 record.get("summary") or title, record["source"], record["url"], record["published"],
                 stage=stage, company=company if scope == "company" else None, facts=facts,
                 evidence=evidence, notes=notes, method=method,
                 scope=scope, episode=record.get("episode"))

def rss_records(http, name, url):
    response = http.get(url)
    response.raise_for_status()
    items = ET.fromstring(response.content).findall(".//item")
    if not items:
        raise ValueError("RSS не содержит записей")
    for item in items[:100]:
        title = clean(item.findtext("title"))
        link = item.findtext("link")
        try:
            published = parsedate_to_datetime(item.findtext("pubDate")).astimezone(MSK).date().isoformat()
        except (TypeError, ValueError, AttributeError):
            continue
        if not title or not link or not link.startswith("https://"):
            continue
        description = item.findtext("description") or ""
        description = clean(html.fromstring("<div>" + description + "</div>").text_content())
        yield {"source": name, "url": link, "title": title, "published": published, "body": description[:1400]}

def contract_events(payload, companies):
    candidates = [{**c, "notice_title": notice.get("title", "")}
                  for notice in payload.get("results", []) for c in notice.get("contract_results", [])]
    if matched := payload.get("matched_contract"):
        candidates.append(matched)
    for item in candidates:
        reg = item.get("reg_num")
        signed = iso_day(item.get("sign_date"))
        url = item.get("eis_url")
        if not reg or not signed or not url or urlsplit(url).hostname != "zakupki.gov.ru":
            continue
        parts = [item.get("notice_title") or "", item.get("subject") or ""]
        parts += [x.get("name", "") for x in item.get("contract_products", [])]
        subject = clean(" ".join(parts))
        suppliers = item.get("legal_entity_suppliers") or [{"inn": item.get("supplier_inn")}]
        for supplier in suppliers:
            company = companies.get(supplier.get("inn"))
            if not company:
                continue
            facts = {"Реестровый номер": reg, "Роль": "Поставщик", "Заказчик": item.get("customer_name"),
                     "Предмет": subject or None}
            if item.get("price") is not None and item.get("currency") == "RUB":
                facts["Цена контракта"] = rub(item["price"])
            industrial = bool(subject and industrial_purchase(subject))
            if not subject:
                continue
            stage = "fact" if industrial and item.get("status") == "execution" else "review"
            notes = [] if industrial else ["Предмет закупки за границами промышленного пилота или требует уточнения."]
            if stage == "review" and industrial:
                notes.append("Источник не подтвердил действующую стадию исполнения. Уточнить стадию перед предложением.")
            yield Event(f"contract:{reg}:{company.inn}", "contract_signed", "Подписан контракт",
                        subject, "СпросРадар · Реестр контрактов ЕИС", url, signed, signed, stage, company,
                        facts, notes=notes, method="TF-IDF и линейный SVM + реквизиты контракта")
