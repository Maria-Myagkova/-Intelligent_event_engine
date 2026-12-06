"""Rank product descriptions and check whether the event describes an open need."""

from dataclasses import dataclass
from functools import lru_cache
import json
import re

import numpy as np
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import FeatureUnion
from sklearn.preprocessing import normalize

from backend.app.domain.models import Event


from backend.app.core.paths import FIXTURES

FIXTURE = FIXTURES / "product_recommender.json"
EXCLUDED_FACTS = {
    "Источник записи", "Метод извлечения", "Инн", "Номер записи",
    "Реестровый номер", "Номер закупки", "Организация", "Заказчик",
}
STAGES = {"fact": "факт", "plan": "план"}


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    url: str
    description: str
    check: str


def compact(value):
    return " ".join(str(value).split())


def event_fields(event: Event):
    """Use source text and observed facts, excluding identities and existing decisions."""
    company = event.company
    facts = {**event.facts, "Отрасль": "Промышленная робототехника", "Роль компании": company.role}
    details = [event.title, event.description]
    details.extend(
        f"{label}: {value}"
        for label, value in facts.items()
        if label[:1].isupper() and label not in EXCLUDED_FACTS and value not in (None, "")
    )
    name = re.compile(re.escape(company.name), re.IGNORECASE) if len(company.name) > 4 else None

    def redact(value):
        value = name.sub("компания", value) if name else value
        return compact(re.sub(r"\b\d{10,}\b", "", value))

    normalized = [compact(part) for part in details if part]
    text = redact(". ".join(dict.fromkeys(normalized)))
    return (
        f"{text}. Статус сведений: {STAGES[event.stage]}. Компания установлена.",
        redact(event.description or event.title),
    )


def last_sentence(text):
    return re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«])", text.strip())[-1]


def threshold_for(scores, needs):
    """Calibrate with twice the cost for an unnecessary suggestion."""
    minimum_true_positives = np.ceil(.65 * np.count_nonzero(needs))
    best_cost = None
    selected = None
    for threshold in np.r_[np.nextafter(scores.min(), -np.inf), np.unique(scores)]:
        passed = scores >= threshold
        positives = np.count_nonzero(passed & needs)
        if positives < minimum_true_positives:
            continue
        false_positives = np.count_nonzero(passed & ~needs)
        cost = (2 * false_positives - positives, false_positives, -positives)
        if best_cost is None or cost < best_cost:
            best_cost, selected = cost, float(threshold)
    return selected


class ProductRecommender:
    def __init__(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.products = tuple(Product(**row) for row in data["products"])
        self.by_id = {product.id: product for product in self.products}
        self.by_id.update({row["id"]: Product(**row) for row in data["case_products"]})
        self.product_count = len(self.products)
        descriptions = [product.description for product in self.products] + data["no_offer_descriptions"]
        positive = data["open_need_examples"]
        training = positive + data["other_examples"]
        needs = np.arange(len(training)) < len(positive)

        self.text = FeatureUnion([
            ("word", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)),
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)),
        ])
        self.text.fit(descriptions + training)
        self.catalog = normalize(self.text.transform(descriptions))
        lexical = normalize(self.text.transform(training))
        scores = (lexical @ self.catalog.T).toarray()
        self.match_threshold = threshold_for(
            scores[:, :self.product_count].max(axis=1) - scores[:, self.product_count:].max(axis=1),
            needs,
        )

        statements = [last_sentence(text) for text in training]
        self.state = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
        self.state.fit(statements)
        features = self.state_features(lexical, statements)
        self.need = LogisticRegression(C=8.0, max_iter=500, random_state=17)
        folds = StratifiedKFold(n_splits=6, shuffle=True, random_state=17)
        validation = cross_val_predict(self.need, features, needs, cv=folds, method="predict_proba")[:, 1]
        self.need_threshold = threshold_for(validation, needs)
        self.need.fit(features, needs)

    def state_features(self, lexical, statements):
        return normalize(hstack((lexical, self.state.transform(statements)), format="csr"))

    def suggest(self, text: str, narrative: str) -> tuple[Product, float] | None:
        lexical = normalize(self.text.transform([text]))
        scores = (lexical @ self.catalog.T).toarray()[0]
        best = int(scores[:self.product_count].argmax())
        if scores[best] - scores[self.product_count:].max() < self.match_threshold:
            return None

        features = self.state_features(lexical, [last_sentence(narrative)])
        if self.need.predict_proba(features)[0, 1] < self.need_threshold:
            return None
        return self.products[best], float(scores[best])


@lru_cache(maxsize=1)
def product_recommender() -> ProductRecommender:
    return ProductRecommender()


@lru_cache(maxsize=2048)
def suggest_product(text: str, narrative: str) -> tuple[Product, float] | None:
    return product_recommender().suggest(text, narrative)
