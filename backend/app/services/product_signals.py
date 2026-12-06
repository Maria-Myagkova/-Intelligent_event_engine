"""Map observed signals to conditional product hypotheses for a manager."""

from backend.app.ml.product_recommender import product_recommender


# The pilot event kinds and the archive trigger IDs belong to different catalogs.
CONTRACT = ("contract", "Есть расходы на исполнение до оплаты по подходящему госконтракту.")
FACTORING = ("factoring", "Поставка или этап приняты, оплата отложена и требование к покупателю подтверждено.")
GUARANTEE = ("guarantee", "Требование об обеспечении действует, заказчик принимает банковскую гарантию.")
EQUIPMENT = ("equipment", "В бюджете есть предстоящая закупка оборудования с непокрытыми расходами.")
LEASING = ("leasing", "Оборудование ещё предстоит приобрести и доступна финансовая аренда.")
DEVELOPMENT = ("development", "У следующего этапа проекта утверждён бюджет и есть непокрытые расходы.")
COFINANCING = ("development", "У проекта есть расходы, которые не покрывают господдержка и собственные средства.")
WORKING = ("working", "До поступления выручки нужно профинансировать конкретную закупку или запуск.")
LINE = ("line", "В нескольких циклах закупки требуются повторные выборки оборотных средств.")
VED = ("ved", "По внешнеторговому договору предстоят расчёты или валютный контроль.")

ARCHIVE_PRODUCTS = {
    "T051": (GUARANTEE, CONTRACT),
    "T052": (CONTRACT,),
    "T053": (CONTRACT, WORKING),
    "T054": (CONTRACT, FACTORING),
    "T055": (LINE,),
    "T066": (WORKING,),
    "T067": (WORKING, EQUIPMENT),
    "T068": (LEASING, EQUIPMENT),
    "T071": (DEVELOPMENT, LEASING),
    "T072": (WORKING,),
    "T073": (WORKING,),
    "T084": (WORKING,),
    "T091": (VED,),
    "T092": (VED, WORKING),
    "T093": (VED,),
    "T096": (COFINANCING,),
    "T102": (CONTRACT,),
    "T103": (FACTORING,),
    "T104": (CONTRACT, LINE),
    "T105": (COFINANCING,),
    "T107": (WORKING,),
    "T109": (WORKING, LEASING),
    "T111": (LEASING, EQUIPMENT),
    "T112": (GUARANTEE,),
    "T113": (WORKING,),
}

RISK_CHECKS = {
    "tax": "Сверить актуальный долг и даты срезов ФНС.",
    "court": "Сверить роль компании, сумму требования и стадию дела.",
    "enforcement": "Сверить остаток, статус и основания взыскания.",
    "insolvency": "Сверить последнюю стадию дела и публикацию ЕФРСБ.",
    "finance": "Сверить сопоставимую отчётность и причины изменения показателя.",
    "corporate": "Сверить актуальный статус компании и записи ЕГРЮЛ.",
    "orders": "Уточнить статус контракта, причину события и долю выручки под риском.",
    "execution": "Сверить стадию исполнения, сроки приёмки и оплаты.",
    "validation": "Проверить срок действия документов и статус продукции.",
    "capacity": "Уточнить статус производства и влияние события на исполнение заказов.",
    "sites": "Сверить сроки простоя площадки и влияние на действующие заказы.",
    "supply": "Уточнить сроки поставки компонентов и наличие альтернативы.",
    "hiring": "Сверить кадровые сведения и влияние на действующие проекты.",
    "support": "Сверить статус программы, остаток финансирования и обязательства.",
    "compliance": "Сверить действительность разрешения и требования к проекту.",
}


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


def archive_options(trigger_id, reason):
    return product_options(ARCHIVE_PRODUCTS.get(trigger_id, ()), reason)
