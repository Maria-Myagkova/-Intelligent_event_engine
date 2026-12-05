"""Rare-event model selection, independent calibration and fixed-budget metrics."""

import numpy as np
from lightgbm import LGBMClassifier
from sklearn.metrics import average_precision_score, brier_score_loss


def probabilities(estimator, features):
    if isinstance(estimator, LGBMClassifier):
        return estimator.booster_.predict(features, num_threads=1)
    return estimator.predict_proba(features)[:, 1]


def average_precision(y, score):
    return float(average_precision_score(y, score)) if y.any() else 0.0


def rank_score(reference, values):
    lo = np.searchsorted(reference, values, side="left")
    hi = np.searchsorted(reference, values, side="right")
    return np.clip(np.rint(1 + 99 * (lo + hi) / (2 * len(reference))), 1, 100).astype(np.int16)


def evaluate(y, probability, day=None, budget=.05):
    y = np.asarray(y, dtype=bool)
    probability = np.asarray(probability, dtype=float)
    if len(y) == 0:
        raise ValueError("An evaluation split cannot be empty")
    k = max(1, int(np.ceil(budget * len(y))))
    order = np.argsort(-probability, kind="stable")[:k]
    positive = int(y.sum())
    caught = int(y[order].sum())
    result = {
        "n": len(y), "positive": positive, "prevalence": positive / len(y),
        "ap": average_precision(y, probability), "brier": float(brier_score_loss(y, np.clip(probability, 0, 1))),
        "budget_n": k, "positive_in_budget": caught, "precision_at_5pct": caught / k,
        "recall_at_5pct": caught / positive if positive else None,
    }
    if day is not None:
        leads = np.asarray(day)[order][y[order]]
        result.update(median_lead_days=float(np.median(leads)) if len(leads) else None,
                      detected_30d_or_earlier=int((leads >= 30).sum()), detected_60d_or_earlier=int((leads >= 60).sum()),
                      early_ap_30plus=average_precision(np.asarray(day) >= 30, probability))
    return result
