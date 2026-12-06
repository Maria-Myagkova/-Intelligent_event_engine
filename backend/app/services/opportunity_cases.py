"""Curated product hypotheses for public events and labeled training cases."""
from dataclasses import replace
from functools import lru_cache
import json

from backend.app.core.paths import FIXTURES
from backend.app.domain.models import Event


@lru_cache(maxsize=1)
def cases():
    rows = json.loads((FIXTURES / "opportunity_cases.json").read_text(encoding="utf-8"))
    return {row["id"]: row for row in rows}


def opportunity_case(event):
    row = cases().get(event.key)
    if row and event.company and event.company.inn == row["inn"]:
        return row
    return None


def add_opportunity_cases(store):
    observations = {event.key: event for event, _, _ in store.observations()}
    companies = store.companies()
    for row in cases().values():
        company = companies.get(row["inn"])
        if not company or not company.active:
            continue
        if "telegram_kind" in row:
            source = observations.get(row["id"])
            if source and source.kind == "telegram_news_review":
                store.add(replace(
                    source, company=company, kind=row["telegram_kind"], stage="fact", scope="company",
                    description=row["summary"], evidence=[{"quote": row["summary"], "url": source.url}],
                    method="Сверка публичной публикации и ИНН из справочника", baseline=False,
                ), notify=False)
        if "anchor" in row:
            anchor = observations.get(row["anchor"])
            if not anchor or not anchor.company or anchor.company.inn != company.inn:
                continue
            store.add(Event(
                key=row["id"], kind="opportunity_scenario", title=row["title"],
                description=row["assumption"], source="Учебный сценарий", url=anchor.url,
                published="2026-12-06", stage="plan", company=company,
                facts={"Рыночный контекст": anchor.title},
                evidence=[{"quote": f"Публичный контекст сценария: {anchor.title}", "url": anchor.url}],
                notes=["Условия сценария учебные. Источник описывает рыночный контекст."],
                method="Учебная гипотеза по мотивам публичного события", baseline=True, demo_case=True,
            ), notify=False)
