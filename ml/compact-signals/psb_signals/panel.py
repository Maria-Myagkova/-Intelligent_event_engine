"""Synthetic company histories and the shared point-in-time feature contract."""

from dataclasses import dataclass
from datetime import date

import numpy as np

from .catalog import FAMILY_CODES, FAMILY_INDEX, FAMILIES
from .news import LABELS, TEXT_TRIGGER, text_probabilities


SECTORS = ("robotics", "automation", "components", "service", "medtech", "other")
FIELDS = ("company_age_years", "annual_revenue_rub", "revenue_yoy", "tax_debt_to_revenue", "current_ratio",
          "orders_yoy", "employees_yoy", "open_project_count", "own_funds_share", "budget_gap_share")
SPLITS = ("train", "select", "calibrate", "weights", "weight_select", "test", "stress")
TRIGGER_COUNT = 113


@dataclass
class Panel:
    company: np.ndarray
    cutoff: np.ndarray
    split: np.ndarray
    sector: np.ndarray
    fields: np.ndarray
    age: np.ndarray
    quality: np.ndarray
    coverage: np.ndarray
    origin: np.ndarray
    project: np.ndarray
    news: np.ndarray

    def recency(self):
        return (self.age >= 0) * self.quality * np.exp(-np.maximum(self.age, 0) / 85)


@dataclass
class Outcomes:
    triggers: np.ndarray
    need_day: np.ndarray
    adverse_day: np.ndarray


def transform_fields(raw):
    value = raw.copy().astype(np.float32)
    value[:, 1] = np.log1p(np.fmax(value[:, 1], 0))
    value[~np.isfinite(raw)] = np.nan
    return value


def feature_context(panel):
    marker = panel.recency()
    family_strength = np.column_stack([marker[:, np.array(list(FAMILY_CODES[f])) - 1].max(axis=1) for f in FAMILIES])
    family_coverage = np.column_stack([panel.coverage[:, np.array(list(FAMILY_CODES[f])) - 1].mean(axis=1) for f in FAMILIES])
    common = np.column_stack((transform_fields(panel.fields), np.eye(len(SECTORS))[panel.sector], panel.news,
                              family_strength, family_coverage)).astype(np.float32)
    return common, marker


def trigger_features(panel, feature_cache, trigger_index):
    common, marker = feature_cache
    return np.column_stack((common, marker[:, trigger_index], panel.coverage[:, trigger_index])).astype(np.float32)


def trigger_rule(features, family):
    group_col = len(FIELDS) + len(SECTORS) + len(LABELS) + FAMILY_INDEX[family]
    return np.clip(.015 + .35 * features[:, -2] + .23 * features[:, group_col], .002, .93)


def panel_from_case(case, text_model, trigger_ids=None):
    cutoff = date.fromisoformat(case["as_of"]).toordinal()
    if not case.get("identity_verified", False):
        case = {k: case[k] for k in ("company_id", "as_of", "sector") if k in case}
    sector = SECTORS.index(case.get("sector", "other"))
    fields = np.asarray([[case.get("features", {}).get(key, np.nan) for key in FIELDS]], dtype=np.float32)
    codes = tuple(trigger_ids) if trigger_ids is not None else tuple(f"T{i:03}" for i in range(1, TRIGGER_COUNT + 1))
    positions = {code: i for i, code in enumerate(codes)}
    shape = (1, len(codes))
    age = np.full(shape, -1, dtype=np.int16)
    quality = np.zeros(shape, dtype=np.float32)
    coverage = np.zeros(shape, dtype=bool)
    origin = np.zeros(shape, dtype=np.int32)
    project = np.zeros(shape, dtype=np.int32)
    keys, projects = {}, {}

    def coerce_trigger(value):
        if value not in positions:
            raise ValueError(f"Unknown trigger code: {value}")
        return positions[value]

    for id_ in case.get("covered_triggers", ()):
        coverage[0, coerce_trigger(id_)] = True

    def add(id_, elapsed, trust, origin_key, project_key):
        if elapsed < 0 or elapsed > 730:
            return
        if quality[0, id_] * np.exp(-max(age[0, id_], 0) / 85) >= trust * np.exp(-elapsed / 85):
            return
        age[0, id_] = elapsed
        quality[0, id_] = trust
        origin[0, id_] = keys.setdefault(origin_key, len(keys)+1) if origin_key else 0
        project[0, id_] = projects.setdefault(project_key, len(projects)+1) if project_key else 0
        coverage[0, id_] = True

    for observation in case.get("observations", ()):
        event_day = date.fromisoformat(observation["event_date"]).toordinal()
        available = date.fromisoformat(observation["available_at"]).toordinal()
        if available > cutoff or event_day > cutoff:
            continue
        certainty = 0.94 if observation.get("verified") and observation.get("origin_id") else 0.50
        add(coerce_trigger(observation["trigger_id"]), cutoff-event_day, certainty,
            observation.get("origin_id"), observation.get("project_id"))

    eligible_news = {}
    for record in case.get("news", ()):
        when = date.fromisoformat(record["available_at"]).toordinal()
        published = date.fromisoformat(record["published_at"]).toordinal()
        if max(when, published) <= cutoff and cutoff-published <= 90:
            eligible_news.setdefault(record.get("origin_id") or record["text"], record)
    news = np.zeros((1, len(LABELS)), dtype=np.float32)
    if eligible_news:
        news_rows = list(eligible_news.values())
        text_scores = text_probabilities(text_model, [r["text"] for r in news_rows])
        news[0] = text_scores.max(axis=0)
        for label, id_ in TEXT_TRIGGER.items():
            feature = LABELS.index(label)
            worker = int(np.argmax(text_scores[:, feature]))
            score = float(text_scores[worker, feature])
            if score < .44:
                continue
            record = news_rows[worker]
            elapsed = cutoff-date.fromisoformat(record["published_at"]).toordinal()
            add(coerce_trigger(f"T{id_:03}"), elapsed, .35 + .26*score, record.get("origin_id"), record.get("project_id"))

    return Panel(np.array([case["company_id"]]), np.array([cutoff]), np.array([-1], dtype=np.int8),
                 np.array([sector], dtype=np.int8), fields, age, quality, coverage, origin, project, news)
