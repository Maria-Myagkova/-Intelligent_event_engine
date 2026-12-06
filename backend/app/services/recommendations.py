from datetime import date, datetime
import re

from backend.app.domain.models import Event, MSK, source_links
from backend.app.ml.product_recommender import compact, event_fields, suggest_product
from backend.app.services.opportunity_cases import opportunity_case
from backend.app.services.product_signals import (
    COFINANCING, CONTRACT, DEVELOPMENT, EQUIPMENT, GUARANTEE, LEASING, VED, WORKING,
    product_options,
)


def action(rule_id, name, why, next_step, products=(), *, kind="offer", urgent=False, headline=None, risk=False):
    if risk:
        kind = 'risk'
    ranked = sorted(products, key=lambda product: product["priority"], reverse=True)
    title = headline or (ranked[0]["name"] if ranked else next_step)
    risk = kind == "risk"
    return {
        "rule": {
            "id": rule_id, "name": name, "product": ranked[0]["name"] if ranked else title,
            "checks": " ".join(p["check"] for p in ranked) if ranked else next_step,
        },
        "headline": title,
        "kind": kind,
        "importance": "Высокая" if risk else "Средняя",
        "urgency": "До следующего предложения" if risk else "При ближайшем контакте",
        "urgent": urgent,
        "next": next_step,
        "why": why,
        "products": ranked,
    }

def project_ids(text):
    return set(re.findall(r'проект\w*\s*(?:№|номер)\s*([\w/-]*\d[\w/-]*)', text, re.I))


def refine_with_history(event, recommendation, history):
    if not recommendation or recommendation['kind'] not in {'offer', 'hypothesis'} or event.kind != 'investment_plan':
        return recommendation
    project = event.facts.get('project_id')
    evidence = ' '.join(item['quote'] for item in event.evidence)
    for related in history:
        if not related.facts.get('funding_received') or related.company.inn != event.company.inn:
            continue
        reference = related.facts.get('project_id')
        same_project = ((event.episode and event.episode == related.episode)
                        or (reference and (reference == project or reference in project_ids(evidence))))
        if same_project:
            recommendation['next'] = 'Сверить уже полученное финансирование и уточнить остаток бюджета по этому проекту.'
            recommendation['why'] += ' По этому проекту есть подтверждение полученного финансирования.'
            recommendation['rule']['checks'] = recommendation['next']
            recommendation['context_evidence'] = {'url': source_links(related.url)['url'], 'source': related.source}
            for product in recommendation['products']:
                product['check'] = f"{recommendation['next']} {product['check']}"
            break
    return recommendation


def risk_action(event: Event, age: int):
    if event.kind in {"tax_debt", "tax_debt_appeared"}:
        return action(
            "T001", "ФНС опубликовала положительную задолженность",
            "Сумма относится к указанной дате среза ФНС.",
            "Проверить актуальный остаток и причину задолженности перед обсуждением финансирования.",
            kind="risk", urgent=age <= 2, headline="Сверить актуальный долг по ФНС",
        )
    if event.kind == "tax_debt_change":
        return action(
            "T002", "Опубликованная налоговая задолженность выросла",
            "В двух сопоставимых срезах есть положительные значения по одному ИНН.",
            "Сверить суммы, даты срезов и возможные корректировки ФНС.",
            kind="risk", headline="Сверить рост долга по срезам ФНС",
        )
    if event.kind == "rnp":
        return action(
            "T059", "Найдена действующая запись в РНП",
            "Совпали ИНН, идентификатор записи и период действия.",
            "Сверить статус записи и обстоятельства её появления.",
            kind="risk", headline="Сверить действующую запись в РНП",
        )
    return None


def clarification(event: Event):
    """Keep useful follow-up questions for the existing verified commercial signals."""
    if event.kind == "registration":
        question = "Уточнить, открыт ли уже счёт и нужны ли расчётные услуги."
    elif event.kind == "contract_signed" and event.stage == "fact":
        question = "Уточнить размер аванса, график оплаты и расходы до приёмки."
    elif event.kind == "tender_awarded" and event.facts.get("open_security"):
        question = "Уточнить вид, сумму и срок предоставления обеспечения."
    elif event.kind == "foreign_trade" and event.stage == "fact":
        question = "Уточнить банк, валюту и сроки оплаты по договору."
    elif event.kind == "investment_plan" and event.facts.get("project_evidence"):
        question = "Уточнить бюджет и потребность в финансировании проекта."
    elif event.kind == "expansion" and event.facts.get("future_spend"):
        question = "Уточнить расходы и доступное финансирование следующего этапа."
    elif event.kind == "support_candidate":
        question = "Сверить требования программы и потребность в софинансировании."
    else:
        return None
    return action(
        TRIGGER_BY_KIND[event.kind], event.title,
        "По карточке требуется подтвердить потребность в продукте.",
        question, kind="clarify", headline=question.rstrip("."),
    )


def structured_scenarios(event: Event):
    if event.kind == "contract_signed" and event.stage == "fact" and event.facts.get("Роль") == "Поставщик":
        return (CONTRACT,), "Компания указана поставщиком по действующему профильному контракту."
    if event.kind == "tender_awarded" and event.facts.get("open_security"):
        return (GUARANTEE,), "По выигранной закупке осталось действующее требование об обеспечении."
    if event.kind == "investment_plan" and event.facts.get("project_evidence"):
        return (DEVELOPMENT, EQUIPMENT), "Есть положительное заключение экспертизы по будущему производственному проекту."
    if event.kind == "grant_support" and event.stage == "fact" and event.facts.get("Размер по записи"):
        return (COFINANCING,), "ФНС опубликовала запись о предоставлении гранта или субсидии."
    if event.kind == "expansion" and event.facts.get("future_spend"):
        return (LEASING, WORKING), "Источник указывает на предстоящие расходы следующего этапа расширения."
    if event.kind == "foreign_trade" and event.stage == "fact":
        return (VED,), "Есть подтверждённое внешнеторговое событие по компании."
    return (), ""


def recommend(event: Event, today: date | None = None, *, allow_products=True):
    if not event.company or not event.company.active or event.stage in {"review", "context"}:
        return None
    try:
        age = ((today or datetime.now(MSK).date()) - date.fromisoformat(event.published[:10])).days
    except ValueError:
        return None
    if age < 0:
        return None

    case = opportunity_case(event) if allow_products else None
    if case and (event.demo_case or age <= 180):
        reason = case.get("reason", case.get("assumption"))
        products = product_options(case["products"], reason)
        return action(
            TRIGGER_BY_KIND.get(event.kind, "product-case"), event.title, reason, products[0]["check"],
            products, kind="hypothesis",
        )
    if event.demo_case or age > 120:
        return None

    risk = risk_action(event, age)
    if risk or not allow_products:
        return risk
    if event.scope != "company":
        return None
    if event.stage not in {"fact", "plan"}:
        return clarification(event)

    scenarios, reason = structured_scenarios(event)
    if scenarios:
        products = product_options(scenarios, reason)
        return action(
            TRIGGER_BY_KIND[event.kind], event.title, reason, products[0]["check"],
            products, kind="hypothesis",
        )
    match = suggest_product(*event_fields(event))
    if match is None:
        return clarification(event)

    product, similarity = match
    reason = compact(event.description or event.title)
    if len(reason) > 400:
        reason = reason[:400].rsplit(" ", 1)[0] + "…"
    return action(
        TRIGGER_BY_KIND.get(event.kind, "product-recommender"), event.title,
        "Сведения о потребности из карточки сопоставлены с описанием продукта.",
        product.check,
        [{
            "id": product.id, "name": product.name, "url": product.url,
            "priority": round(100 * similarity), "reason": reason, "check": product.check,
        }],
    )


TRIGGER_BY_KIND = {
    "tax_debt": "T001", "tax_debt_change": "T002", "tax_offence": "T005",
    "tax_debt_appeared": "T001", "tax_debt_decreased": "T007", "pilot_completed": "T066",
    "registration": "T047", "contract_signed": "T052", "tender_awarded": "T051", "rnp": "T059",
    "product_announcement": "T061", "product_registry": "T062",
    "expansion": "T067", "investment_plan": "T071", "foreign_trade": "T091", "support_program": "T095",
    "support_candidate": "T095", "grant_support": "T096", "support_awarded": "T096",
    "bankruptcy_review": "T024–T027", "court_review": "T011–T020",
}
