
from datetime import date, datetime
import re

from .domain import Event, MSK, source_links

BANK = "https://www.psbank.ru/business"
PRODUCTS = {
    "equipment": ("Кредит ПСБ на оборудование", BANK + "/loans/kredit-na-oborudovanie-dlya-biznesa"),
    "development": ("Кредит-Бизнес ПСБ", BANK + "/loans/creditbusiness"),
    "working": ("Возобновляемая кредитная линия ПСБ", BANK + "/loans/open_limit"),
    "contract": ("Кредит ПСБ на исполнение госконтракта", BANK + "/loans/contractual"),
    "guarantee": ("Банковская гарантия ПСБ", BANK + "/loans/guaranties"),
    "rko": ("Расчётный счёт ПСБ", BANK + "/cashservice"),
    "ved": ("Услуги ВЭД ПСБ", BANK + "/ved"),
}

def recommendation(code, rank, reason, check):
    name, url = PRODUCTS[code]
    return {"id": code, "name": name, "url": url, "priority": rank, "reason": reason, "check": check}

def action(rule_id, name, why, next_step, products=(), risk=False, urgent=False):
    ranked = sorted(products, key=lambda product: product["priority"], reverse=True)
    return {
        "rule": {"id": rule_id, "name": name,
                 "product": ranked[0]["name"] if ranked else "Проверить риск компании",
                 "checks": " ".join(p["check"] for p in ranked) if ranked else next_step},
        "kind": "risk" if risk else "offer",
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
    if not recommendation or recommendation['kind'] != 'offer' or event.kind != 'investment_plan':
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


def recommend(event: Event, today: date | None = None):
    if not event.company or not event.company.active or event.stage in {"review", "context"}:
        return None
    try:
        age = ((today or datetime.now(MSK).date()) - date.fromisoformat(event.published[:10])).days
    except ValueError:
        return None
    if age < 0 or age > 120:
        return None

    if event.kind in {"tax_debt", "tax_debt_appeared"}:
        return action(
            "T001", "ФНС опубликовала положительную задолженность",
            "Сумма относится к указанной дате среза ФНС.",
            "Проверить актуальный остаток и причину задолженности до обсуждения финансирования.",
            risk=True, urgent=age <= 2,
        )
    if event.kind == "tax_debt_change":
        return action(
            "T002", "Опубликованная налоговая задолженность выросла",
            "В двух сопоставимых срезах есть положительные значения по одному ИНН.",
            "Сверить суммы, дату и возможные корректировки ФНС.",
            risk=True,
        )
    if event.kind == "rnp":
        return action(
            "T059", "Найдена действующая запись в РНП",
            "Совпали ИНН, идентификатор записи и период действия.",
            "Проверить действующую запись и обстоятельства перед обсуждением гарантии.",
            risk=True,
        )
    if event.kind == "registration":
        return action(
            "T047", "Подтверждено создание юридического лица группы",
            "Реестровое изменение подтверждает новое юрлицо и связь с группой.",
            "Уточнить, открыт ли уже счёт и нужны ли расчётные услуги.",
            [recommendation("rko", 90, "Новому юрлицу предстоит организовать расчёты.",
                            "Проверить, открыты ли расчётные счета.")],
        )
    if event.kind == "contract_signed" and event.stage == "fact":
        products = [recommendation(
            "contract", 90, "Подтверждён подписанный профильный контракт с компанией в роли поставщика.",
            "Уточнить действующий статус, опыт сопоставимых контрактов, аванс и необходимость оборотных средств.",
        )]
        return action("T052", "Подписан профильный контракт", products[0]["reason"],
                      "Проверить график оплаты и расходы до приёмки.", products)
    if event.kind == "tender_awarded" and event.facts.get("open_security"):
        return action("T051", "Подтверждён победитель и открыт срок обеспечения",
                      "В итоговом протоколе назван поставщик и действует срок обеспечения.",
                      "Уточнить, требуется ли гарантия и каким способом предоставляется обеспечение.",
                      [recommendation("guarantee", 90, "Есть подтверждённое условие обеспечения.",
                                      "Проверить срок, вид обеспечения и условия ПСБ.")])
    if event.kind == "foreign_trade" and event.stage == "fact":
        return action("T091", "Подтверждена внешнеторговая сделка", "Названы стороны и предмет сделки.",
                      "Сверить валюту договора, маршрут и сроки расчёта.",
                      [recommendation("ved", 90, "Сделка может потребовать международных расчётов.",
                                      "Проверить условия и документацию расчётов.")])
    if event.kind == "investment_plan":
        return action(
            "T071", "Проект расширения дошёл до экспертизы",
            "В публикации описан отдельный будущий производственный объект и подтверждена стадия проекта.",
            "Уточнить предстоящие закупки, утверждённый бюджет и незакрытую потребность в финансировании.",
            [
                recommendation("equipment", 85, "Планируется оснащение нового производственного корпуса.",
                               "Уточнить перечень, стоимость и сроки закупки. Сопоставить сумму с лимитом продукта."),
                recommendation("development", 65, "Инвестиционное финансирование может покрыть более широкий этап расширения.",
                               "Уточнить незакрытую сумму и сверить минимальный размер кредита и обеспечение."),
            ],
        ) if event.facts.get("project_evidence") else None
    if event.kind == "expansion" and event.facts.get("future_spend"):
        return action(
            "T067", "Запуск мощностей и подтверждённый следующий этап",
            "Помимо ввода мощности, источник описывает предстоящие производственные затраты.",
            "Уточнить объём финансирования следующего этапа.",
            [recommendation("working", 80, "Новые мощности могут потребовать закупок и пополнения оборотных средств.",
                            "Проверить действующие заказы, расходы и уже привлечённое финансирование.")],
        )
    if event.kind == "support_candidate":
        return action(
            "T095", "Проверить применимость отраслевой программы",
            "Подтверждена роль компании и соответствие известным условиям адресата программы.",
            "Сверить полный набор требований программы и потребность в софинансировании.",
            [recommendation("equipment", 70, "Возможны предстоящие закупки оборудования.",
                            "Уточнить проект и условия программы, включая ограничения на совмещение мер.")],
        )
    return None

TRIGGER_BY_KIND = {
    "tax_debt": "T001", "tax_debt_change": "T002", "tax_offence": "T005",
    "tax_debt_appeared": "T001", "tax_debt_decreased": "T007", "pilot_completed": "T066",
    "contract_signed": "T052", "tender_awarded": "T051", "rnp": "T059",
    "product_announcement": "T061", "product_registry": "T062",
    "expansion": "T067", "investment_plan": "T071", "support_program": "T095",
    "support_candidate": "T095", "grant_support": "T096", "support_awarded": "T096",
    "bankruptcy_review": "T024–T027", "court_review": "T011–T020",
}
