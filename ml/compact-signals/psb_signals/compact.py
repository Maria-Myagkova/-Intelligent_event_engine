"""One shared forecast and fixed-width features for the two priority models."""

from collections import defaultdict
from dataclasses import replace

import numpy as np
from scipy.special import expit

from .catalog import FAMILIES, FAMILY_INDEX
from .fusion import EDGES, RouteModel, _best_edge, _bounded_logistic, dedup_same_evidence, signal_strength
from .modeling import evaluate, probabilities, rank_score
from .panel import trigger_features, trigger_rule


ROUTES = ("opportunity", "risk", "mitigant", "context")


def shared_features(panel, cache, index, trigger, rows):
    common, marker = cache
    base = np.column_stack((common[rows], marker[rows, index], panel.coverage[rows, index])).astype(np.float32)
    metadata = np.zeros(len(FAMILIES) + len(ROUTES) + 1, dtype=np.float32)
    metadata[FAMILY_INDEX[trigger.family]] = 1
    metadata[len(FAMILIES) + ROUTES.index(trigger.route)] = 1
    metadata[-1] = trigger.horizon_days / 90
    return np.column_stack((base, np.broadcast_to(metadata, (len(base), len(metadata)))))


def predict_trigger(model, panel, cache, index, trigger, rows):
    if model is None:
        return trigger_rule(trigger_features(panel, cache, index)[rows], trigger.family)
    return probabilities(model, shared_features(panel, cache, index, trigger, rows))


def forecast_panel(model, panel, cache, triggers, rows=slice(None)):
    if model is not None and len(panel.company) <= 128:
        features = [shared_features(panel, cache, i, t, rows) for i, t in enumerate(triggers)]
        return probabilities(model, np.concatenate(features)).reshape(len(triggers), -1).T
    return np.column_stack([predict_trigger(model, panel, cache, i, t, rows) for i, t in enumerate(triggers)])


def trigger_scale(panel, triggers, probabilities_, references, forecast_enabled):
    score = np.column_stack([rank_score(references[t.family], probabilities_[:, i]) for i, t in enumerate(triggers)])
    active = (panel.age >= 0) & (panel.age <= 90)
    confirmed = active & (panel.quality >= .8) & (panel.origin > 0)
    candidate = active & ~confirmed
    available = active | (panel.coverage & forecast_enabled)
    q = np.where(active, panel.recency(), np.where(available, .52, 0)).astype(np.float32)
    score = np.where(available, score, 50)
    score = np.where(candidate, np.maximum(score, np.rint(50 + 50 * panel.quality)), score)
    score = np.where(confirmed, 100, score).astype(np.int16)
    status = np.where(confirmed, "confirmed_fact", np.where(candidate, "unverified_candidate",
                     np.where(available, "forecast", "missing_source")))
    return score, status, q, signal_strength(score, q), confirmed, available


def category_inputs(panel, triggers, signal, confirmed, route, aggregation):
    directions = np.array([t.route for t in triggers])
    groups = np.array([FAMILY_INDEX[t.family] for t in triggers])
    value = signal * (directions == route)
    if route == "risk":
        for i in np.flatnonzero((directions == "mitigant") & confirmed.any(axis=0)):
            risks = (directions == "risk") & (groups == groups[i])
            older = np.any(confirmed[:, risks] & (panel.age[:, risks] > panel.age[:, [i]]), axis=1)
            value[:, i] = -signal[:, i] * confirmed[:, i] * older
    value = dedup_same_evidence(value, panel.origin)
    n = len(panel.company)
    features = np.zeros((n, len(FAMILIES)), dtype=np.float32)
    kept = np.zeros_like(value)
    rows = np.arange(n)
    for group in range(len(FAMILIES)):
        cols = np.flatnonzero(groups == group)
        if not len(cols):
            continue
        batch = value[:, cols]
        if aggregation == "strongest":
            plus, minus = batch.argmax(axis=1), batch.argmin(axis=1)
            positive = np.maximum(0, batch[rows, plus])
            negative = np.minimum(0, batch[rows, minus])
            features[:, group] = positive + negative
            kept[rows[positive > 0], cols[plus[positive > 0]]] = positive[positive > 0]
            kept[rows[negative < 0], cols[minus[negative < 0]]] = negative[negative < 0]
        elif aggregation == "diminishing_returns":
            for sign in (1, -1):
                part = np.clip(sign * batch, 0, 1)
                total = 1 - np.prod(1 - part, axis=1)
                features[:, group] += sign * total
                kept[:, cols] += sign * part * (total / np.maximum(part.sum(axis=1), 1e-12))[:, None]
        else:
            raise ValueError(f"Unknown aggregation: {aggregation}")
    return features, kept


def relation_definitions(rules):
    extra = defaultdict(list)
    for index, rule in rules:
        for relation_id, side in rule.links:
            extra[relation_id, side].append(index + 1)
    return tuple(replace(edge, leading=edge.leading + tuple(extra[edge.id, "leading"]),
                         dependent=edge.dependent + tuple(extra[edge.id, "dependent"])) for edge in EDGES)


def relation_matrix(panel, definitions=EDGES):
    return np.column_stack([_best_edge(panel, edge)[0] for edge in definitions])


def precision_and_f1(y, scores, days=None):
    row = evaluate(y, scores, day=days)
    row["f1_at_5pct"] = 2 * row["positive_in_budget"] / (row["budget_n"] + row["positive"])
    return row


def fit_category_models(panel, triggers, signal, confirmed, relations, outcomes):
    train, choose = panel.split == 3, panel.split == 4
    selected, comparison = {}, []
    for route, day in (("opportunity", outcomes.need_day), ("risk", outcomes.adverse_day)):
        y = day > 0
        eligible = np.zeros(len(EDGES), dtype=bool)
        for i, edge in enumerate(EDGES):
            if edge.route != route:
                continue
            yes = train & (relations[:, i] > 0)
            no = train & ~yes
            eligible[i] = yes.sum() >= 30 and y[yes].sum() >= 3 and y[yes].mean() > y[no].mean()
        candidates = {}
        for aggregation in ("strongest", "diminishing_returns"):
            x, _ = category_inputs(panel, triggers, signal, confirmed, route, aggregation)
            for use_edges in (False, True):
                selected_edges = eligible & use_edges
                matrix = np.column_stack((x, relations[:, selected_edges])).astype(np.float64)
                bounds = [2.8] * x.shape[1] + [1.25] * int(selected_edges.sum())
                for l2 in (1., 3., 9.):
                    b, weights = _bounded_logistic(matrix[train], y[train], bounds, l2)
                    edge_weights = np.zeros(len(EDGES))
                    edge_weights[selected_edges] = weights[x.shape[1]:]
                    raw = b + matrix @ weights
                    model = RouteModel(route, b, weights[:x.shape[1]], edge_weights,
                                       np.quantile(raw[choose], np.linspace(0, 1, 199)), use_edges, l2)
                    outcome = precision_and_f1(y[choose], expit(raw[choose]), day[choose])
                    outcome.update(aggregation=aggregation, with_dependencies=use_edges, l2=l2, route=route)
                    key = (outcome["precision_at_5pct"], outcome["f1_at_5pct"])
                    # Preserve useful learned dependencies when the fixed-budget metrics tie.
                    candidates[aggregation, use_edges, l2] = (key + (use_edges,), model)
                    comparison.append(outcome)
        best = max(candidates, key=lambda settings: candidates[settings][0])
        selected[route] = {"model": candidates[best][1], "aggregation": best[0]}
    return selected, comparison


def route_outputs(panel, triggers, strength, confirmed, relations, models):
    group_index = np.array([FAMILY_INDEX[t.family] for t in triggers])
    outputs = {}
    for route, config in models.items():
        model = config["model"]
        features, kept = category_inputs(panel, triggers, strength, confirmed, route, config["aggregation"])
        raw = model.raw(features, relations)
        outputs[route] = {"raw": raw, "score": rank_score(model.percentiles, raw), "synthetic_probability": expit(raw),
                          "trigger_contributions": kept * model.coefficients[group_index],
                          "dependency_contributions": relations * model.edge_coefficients}
    return outputs


def route_trigger_mask(triggers, route):
    return np.array([t.route == route or (route == "risk" and t.route == "mitigant") for t in triggers])
