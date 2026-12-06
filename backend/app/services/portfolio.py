"""Company-level product ranking shared by the API and report export."""

from datetime import date, timedelta
from functools import lru_cache
import json
from pathlib import Path

from backend.app.services.product_signals import ARCHIVE_PRODUCTS, RISK_CHECKS, archive_options


def top_products(candidates, limit=3):
    result = {}
    for candidate in candidates:
        result.setdefault(candidate["id"], candidate)
        if len(result) == limit:
            break
    return list(result.values())


def pilot_portfolio(store, company, today):
    cards = store.events(
        since=(today - timedelta(days=120)).isoformat(), inn=company.inn, today=today,
    ) if company.active else []
    cards = [card for card in cards if not card["demo_case"] and card["source"]["published_at"] <= today.isoformat()]
    actions = [card for card in cards if card["action"]]
    evidence = [
        {
            "trigger_id": card["trigger_id"], "title": card["title"], "status": card["modality"],
            "event_id": card["id"], "date": card["source"]["published_at"], "url": card["source"]["url"],
        }
        for card in cards if card["trigger_id"] and card["lane"] == "ready" and card["modality"] in {"fact", "plan"}
    ]
    products = top_products(
        {**product, "basis": basis, "trigger_id": card["trigger_id"], "evidence_title": card["title"],
         "evidence_date": card["source"]["published_at"], "source_url": card["source"]["url"],
         "event_id": card["id"]}
        for basis in ("offer", "hypothesis")
        for card in actions if card["action"]["kind"] == basis
        for product in card["action"]["products"]
    )
    risk_checks = {}
    for card in actions:
        action = card["action"]
        if action["kind"] == "risk":
            risk_checks.setdefault(action["rule"]["id"], {
                "trigger_id": action["rule"]["id"], "title": action["headline"], "check": action["next"],
                "event_id": card["id"], "source_url": card["source"]["url"],
            })
    return {
        "company_id": company.inn, "name": company.name, "active": company.active,
        "as_of": today.isoformat(), "provenance": "pilot_public_sources",
        "status": "inactive" if not company.active else "ranked" if products else "insufficient_data",
        "products": products, "risk_checks": list(risk_checks.values()),
        "forecast_status": "insufficient_data", "forecasts": [], "observations": evidence,
    }


@lru_cache(maxsize=4)
def archive_cutoffs(directory):
    path = Path(directory) / "results" / "product_forecast_cutoffs.json"
    return json.loads(path.read_text(encoding="utf-8"))


def archive_portfolio(panel, index, triggers, forecasts, cutoffs):
    cutoff = int(panel.cutoff[index])
    age = panel.age[index]
    quality = panel.quality[index]
    seen = (age >= 0) & (age <= 90)
    confirmed = seen & (quality >= .8) & (panel.origin[index] > 0)
    available = panel.coverage[index] & ~seen
    observed = sorted(
        confirmed.nonzero()[0],
        key=lambda i: (int(age[i]), -float(quality[i]), triggers[i].id),
    )
    future = []
    for i in available.nonzero()[0]:
        trigger = triggers[i]
        if trigger.route not in {"opportunity", "risk"}:
            continue
        score = float(forecasts[i])
        threshold = cutoffs[trigger.id]
        if score >= threshold:
            future.append({
                "trigger_id": trigger.id, "title": trigger.name, "route": trigger.route,
                "horizon_days": trigger.horizon_days, "model_score": score, "threshold": threshold,
            })
    future.sort(key=lambda row: (-row["model_score"] / row["threshold"], row["trigger_id"]))

    candidates = []
    risk_checks = {}
    for i in observed:
        trigger = triggers[i]
        event_date = date.fromordinal(cutoff - int(age[i])).isoformat()
        if trigger.id in ARCHIVE_PRODUCTS:
            reason = f"В учебном срезе наблюдался триггер {trigger.id}."
            candidates.extend(
                {**product, "basis": "observed", "trigger_id": trigger.id, "evidence_title": trigger.name,
                 "evidence_date": event_date}
                for product in archive_options(trigger.id, reason)
            )
        if trigger.route == "risk":
            risk_checks.setdefault(trigger.family, {
                "trigger_id": trigger.id, "title": trigger.name,
                "check": RISK_CHECKS.get(trigger.family, "Сверить факт, дату и влияние на действующие проекты."),
            })
    for row in future:
        reason = f"Модель выделила триггер {row['trigger_id']} на горизонте {row['horizon_days']} дней."
        candidates.extend(
            {**product, "basis": "forecast", "trigger_id": row["trigger_id"], "evidence_title": row["title"],
             "model_score": row["model_score"], "horizon_days": row["horizon_days"]}
            for product in archive_options(row["trigger_id"], reason)
        )
    company_id = str(panel.company[index])
    products = top_products(candidates)
    return {
        "company_id": company_id, "name": company_id, "active": None,
        "as_of": date.fromordinal(cutoff).isoformat(), "provenance": "synthetic_dataset",
        "status": "ranked" if products else "insufficient_data",
        "products": products, "risk_checks": list(risk_checks.values())[:3],
        "forecasts": future, "forecast_status": "modelled",
        "observations": [],
    }
