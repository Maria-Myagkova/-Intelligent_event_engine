"""Map observed signals to conditional product hypotheses for a manager."""

from .product_recommender import product_recommender


CONTRACT = ("contract", "Есть расходы на исполнение до оплаты по подходящему госконтракту.")
GUARANTEE = ("guarantee", "Требование об обеспечении действует, заказчик принимает банковскую гарантию.")
EQUIPMENT = ("equipment", "В бюджете есть предстоящая закупка оборудования с непокрытыми расходами.")
LEASING = ("leasing", "Оборудование ещё предстоит приобрести и доступна финансовая аренда.")
DEVELOPMENT = ("development", "У следующего этапа проекта утверждён бюджет и есть непокрытые расходы.")
COFINANCING = ("development", "У проекта есть расходы, которые не покрывают господдержка и собственные средства.")
WORKING = ("working", "До поступления выручки нужно профинансировать конкретную закупку или запуск.")
VED = ("ved", "По внешнеторговому договору предстоят расчёты или валютный контроль.")

def product_options(scenarios, reason):
    products = product_recommender().by_id
    return [
        {
            "id": product.id, "name": product.name, "url": product.url,
            "priority": len(scenarios) - index, "reason": reason,
            "condition": condition, "check": product.check,
        }
        for index, (id_, condition) in enumerate(scenarios)
        for product in (products[id_],)
    ]
