"""Build the scoring vocabulary from the versioned trigger workbook."""

import csv
from dataclasses import dataclass


FAMILY_CODES = {
    "tax": range(1, 11),
    "court": range(11, 21),
    "enforcement": (21, 22, 23, 28, 29),
    "insolvency": (24, 25, 26, 27, 30),
    "finance": range(31, 41),
    "corporate": range(41, 51),
    "orders": (51, 52, 55, 58, 59, 60, 101, 107, 112),
    "execution": (53, 54, 56, 57, 102, 103, 104, 109),
    "validation": (61, 66, 108, 113),
    "capacity": (67, 68, 70, 110, 111),
    "sites": (71, 72, 73, 75, 76, 77, 78, 79),
    "supply": (80, 99),
    "hiring": range(81, 91),
    "trade": (91, 92, 93, 94),
    "support": (95, 96, 100, 105, 106),
    "compliance": (62, 63, 64, 65, 69, 74, 97, 98),
}
FAMILY_NAMES = {
    "tax": "Налоговый долг и нарушения",
    "court": "Иски и судебные решения",
    "enforcement": "Исполнительные производства",
    "insolvency": "Стадии банкротства",
    "finance": "Финансовая динамика",
    "corporate": "Юридические и корпоративные изменения",
    "orders": "Закупки, заказы и договоры",
    "execution": "Стадии исполнения проекта",
    "validation": "Испытания, пилот и технологические релизы",
    "capacity": "Модернизация и масштабирование мощностей",
    "sites": "Площадки и география",
    "supply": "Сбои снабжения",
    "hiring": "Кадровые сигналы",
    "trade": "Внешнеэкономические сделки",
    "support": "Стадии господдержки",
    "compliance": "Допуски, патенты и локализация",
}
FAMILIES = tuple(FAMILY_CODES)
FAMILY_INDEX = {family: i for i, family in enumerate(FAMILIES)}
BY_ID = {i: family for family, ids in FAMILY_CODES.items() for i in ids}
if len(BY_ID) != 113 or sum(map(len, FAMILY_CODES.values())) != 113:
    raise ValueError("Every trigger must be assigned to exactly one family")


@dataclass(frozen=True)
class Trigger:
    id: str
    name: str
    family: str
    route: str
    horizon_days: int
    priority: str
    source: str
    rule: str
    missing: str
    workbook_ml: str


def read_catalog(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [Trigger(**dict(row, horizon_days=int(row["horizon_days"]))) for row in csv.DictReader(handle)]
