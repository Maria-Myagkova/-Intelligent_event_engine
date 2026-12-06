"""Reproduce the model and ensemble comparison for all 113 triggers."""

from pathlib import Path
import sys

from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from radar_ml.all_triggers import load_catalog_panel

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / 'compact-signals'))

from psb_signals.catalog import FAMILIES
from psb_signals.compact import forecast_panel, precision_and_f1, shared_features
from psb_signals.modeling import probabilities
from psb_signals.panel import SPLITS, feature_context
from psb_signals.train_compact import SEED


INCUMBENT = 'LightGBM'
GROUPED = 'LightGBM ×16'
THREE_WAY = 'LightGBM + CatBoost + XGBoost'
METRICS = ('precision_at_5pct', 'recall_at_5pct', 'ap', 'brier')
PAIR_WEIGHTS = (.25, .50, .75)
BOOTSTRAP_REPLICATES = 500


def fit_candidates(triggers, incumbent, panel, outcomes, features):
    training = np.flatnonzero(panel.split == SPLITS.index('train'))
    rng = np.random.default_rng(SEED)
    sample = [np.sort(rng.choice(training, min(len(training), 3200), replace=False)) for _ in triggers]
    x_by_trigger = [shared_features(panel, features, i, t, sample[i]) for i, t in enumerate(triggers)]
    y_by_trigger = [outcomes.triggers[rows, i] > 0 for i, rows in enumerate(sample)]
    x, y = np.concatenate(x_by_trigger), np.concatenate(y_by_trigger)
    shared = {
        INCUMBENT: incumbent,
        'CatBoost': CatBoostClassifier(iterations=160, depth=5, learning_rate=.065, l2_leaf_reg=4,
                                       border_count=63, random_seed=SEED, thread_count=2, verbose=False,
                                       allow_writing_files=False),
        'XGBoost': XGBClassifier(n_estimators=140, max_depth=5, learning_rate=.065, min_child_weight=15,
                                 max_bin=63, subsample=.85, colsample_bytree=.9, reg_lambda=4,
                                 random_state=SEED, n_jobs=2, tree_method='hist'),
        'Logistic': make_pipeline(SimpleImputer(strategy='median', add_indicator=True), StandardScaler(),
                                  LogisticRegression(C=.25, max_iter=160, random_state=SEED)),
    }
    for name in ('CatBoost', 'XGBoost', 'Logistic'):
        shared[name].fit(x, y)
        print(f'{name}: fitted on {len(y):,} company/trigger pairs', flush=True)
    del x, y

    by_family = {}
    params = incumbent.get_params() | {'n_jobs': 2}
    for family in FAMILIES:
        columns = [i for i, trigger in enumerate(triggers) if trigger.family == family]
        estimator = LGBMClassifier(**params)
        estimator.fit(np.concatenate([x_by_trigger[i] for i in columns]),
                      np.concatenate([y_by_trigger[i] for i in columns]))
        by_family[family] = estimator
    print(f'Fitted {len(by_family)} family LightGBMs', flush=True)
    return shared, by_family


def mean_metrics(truth, scores):
    if scores.shape != truth.shape or not np.isfinite(scores).all():
        raise ValueError('Forecasts must cover every company and trigger')
    rows = [precision_and_f1(y, p) for y, p in zip(truth.T, scores.T, strict=True)]
    return {key: np.mean([row[key] for row in rows]) for key in METRICS}


def paired_interval(truth, incumbent, ensemble):
    """Resample companies together so their 113 outcomes and model scores stay paired."""
    size, targets = truth.shape
    budget = int(np.ceil(size * .05))
    # Keep a buffer past the cutoff so the top 5% can be recomputed in each resample.
    orders = [np.argsort(-scores, axis=0, kind='stable')[:2 * budget] for scores in (incumbent, ensemble)]
    positives = [np.take_along_axis(truth, order, axis=0) for order in orders]
    rng = np.random.default_rng(SEED)
    differences = []
    for _ in range(BOOTSTRAP_REPLICATES):
        multiplicity = np.bincount(rng.integers(size, size=size), minlength=size)
        rates = []
        for order, positive in zip(orders, positives, strict=True):
            weights = multiplicity[order]
            cumulative = weights.cumsum(axis=0)
            if (cumulative[-1] < budget).any():
                raise ValueError('Bootstrap queue exhausted its ranking buffer')
            checked = np.minimum(weights, np.maximum(budget - cumulative + weights, 0))
            rates.append((checked * positive).sum() / (budget * targets))
        differences.append(rates[1] - rates[0])
    return np.percentile(differences, [2.5, 97.5])


def main():
    triggers, incumbent, panel, outcomes = load_catalog_panel(ROOT.parent)
    features = feature_context(panel)
    shared, by_family = fit_candidates(triggers, incumbent, panel, outcomes, features)
    combinations = {f'{INCUMBENT} + {member} ({weight:.0%})': (member, weight)
                    for member in ('CatBoost', 'XGBoost', 'Logistic', GROUPED) for weight in PAIR_WEIGHTS}

    def dataset(phase):
        mask = panel.split == SPLITS.index(phase)
        scores = {name: forecast_panel(model, panel, features, triggers, mask) for name, model in shared.items()}
        scores[GROUPED] = np.column_stack([
            probabilities(by_family[t.family], shared_features(panel, features, i, t, mask))
            for i, t in enumerate(triggers)
        ])
        return outcomes.triggers[mask] > 0, scores

    def blend(name, scores):
        if name == THREE_WAY:
            return (scores[INCUMBENT] + scores['CatBoost'] + scores['XGBoost']) / 3
        member, weight = combinations[name]
        return (1 - weight) * scores[INCUMBENT] + weight * scores[member]

    truth, scores = dataset('calibrate')
    for name in (*combinations, THREE_WAY):
        scores[name] = blend(name, scores)
    rows = [dict(phase='calibrate', model=name, **mean_metrics(truth, prediction)) for name, prediction in scores.items()]
    validation = pd.DataFrame(rows).set_index('model').loc[[*combinations, THREE_WAY]]
    chosen = validation.sort_values(['precision_at_5pct', 'ap'], ascending=False).index[0]
    print(f'Ensemble selected on calibration: {chosen}', flush=True)

    intervals = []
    for phase in ('test', 'stress'):
        truth, scores = dataset(phase)
        scores[chosen] = blend(chosen, scores)
        phase_metrics = {name: mean_metrics(truth, prediction) for name, prediction in scores.items()}
        rows.extend(dict(phase=phase, model=name, **metrics) for name, metrics in phase_metrics.items())
        lower, upper = paired_interval(truth, scores[INCUMBENT], scores[chosen])
        improvement = phase_metrics[chosen]['precision_at_5pct'] - phase_metrics[INCUMBENT]['precision_at_5pct']
        intervals.append(dict(phase=phase, ensemble=chosen, companies=len(truth),
                              precision_at_5pct_delta=improvement, ci95_lower=lower, ci95_upper=upper,
                              bootstrap_replicates=BOOTSTRAP_REPLICATES))

    pd.DataFrame(rows).to_csv(ROOT / 'results' / 'forecast_model_comparison.csv', index=False, encoding='utf-8-sig')
    report = pd.DataFrame(intervals)
    report.to_csv(ROOT / 'results' / 'forecast_ensemble_intervals.csv', index=False, encoding='utf-8-sig')
    print(report.to_string(index=False), flush=True)


if __name__ == '__main__':
    main()
