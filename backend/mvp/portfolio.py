"""Company-level product ranking shared by the API and report export."""

from datetime import timedelta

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
    cards = [card for card in cards if card["source"]["published_at"] <= today.isoformat()]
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
