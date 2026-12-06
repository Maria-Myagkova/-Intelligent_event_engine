"""Fit and evaluate the published tabular benchmarks on frozen splits."""
import math

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

SEED = 2026
TAX_BALANCES = ['debt_rub', 'principal_rub', 'penalty_rub', 'fine_rub', 'vat_rub',
                'insurance_rub', 'profit_rub', 'tax_types']


def estimators():
    return {
        'Логистическая регрессия': make_pipeline(
            SimpleImputer(strategy='median', add_indicator=True), StandardScaler(),
            LogisticRegression(C=.55, max_iter=1500, random_state=SEED),
        ),
        'HistGradientBoosting': HistGradientBoostingClassifier(
            max_iter=120, learning_rate=.045, max_leaf_nodes=12, min_samples_leaf=55,
            l2_regularization=2, random_state=SEED,
        ),
        'LightGBM': LGBMClassifier(
            n_estimators=155, learning_rate=.035, num_leaves=12, max_depth=4,
            min_child_samples=45, reg_lambda=4, verbosity=-1, random_state=SEED,
            n_jobs=2, force_col_wise=True,
        ),
        'CatBoost': CatBoostClassifier(
            iterations=210, depth=4, learning_rate=.04, l2_leaf_reg=6, random_seed=SEED,
            verbose=False, allow_writing_files=False, thread_count=2,
        ),
        'XGBoost': XGBClassifier(
            n_estimators=145, max_depth=4, min_child_weight=7, learning_rate=.037,
            reg_lambda=6, subsample=.9, colsample_bytree=.93, random_state=SEED, n_jobs=2,
        ),
    }


def log_money(frame):
    result = frame.copy()
    for col in result.columns:
        if col.endswith('_rub') or col == 'employees':
            result[col] = np.log1p(result[col].clip(lower=0))
    return result


def queue(frame, score, budget):
    ranked = frame.assign(score=np.asarray(score)).sort_values(
        ['as_of', 'score', 'tie'], ascending=[True, False, True],
    )
    return pd.concat([
        block.head(max(1, math.ceil(budget * len(block))))
        for _, block in ranked.groupby('as_of', sort=False)
    ])


def queue_metrics(frame, score, probabilistic=True):
    y = frame.y
    positive = int(y.sum())
    prevalence = y.mean()
    value_total = frame.loc[y.eq(1), 'value'].sum()
    result = {
        'n': len(y), 'positives': positive, 'prevalence': prevalence,
        'ap': average_precision_score(y, score),
        'roc_auc': roc_auc_score(y, score),
        'brier': brier_score_loss(y, score) if probabilistic else None,
    }
    for k in (5, 10, 20):
        selected = queue(frame, score, k / 100)
        hits = selected[selected.y.eq(1)]
        precision = len(hits) / len(selected)
        result.update({
            f'queue{k}': len(selected), f'hits{k}': len(hits),
            f'fp{k}': len(selected) - len(hits), f'miss{k}': positive - len(hits),
            f'p{k}': precision, f'r{k}': len(hits) / positive,
            f'lift{k}': precision / prevalence,
            f'value_recall{k}': hits.value.sum() / value_total if value_total else None,
            f'lead{k}': hits.lead.median() if len(hits) else None,
            f'lead30_fraction{k}': hits.lead.ge(30).mean() if len(hits) else None,
        })
    return result


def fns_tasks(panel, as_of, next_publication, *, restrict_to_published_pair=True, category_buckets=None):
    frame = panel.set_index('company_id').copy()
    frame['tenure_days'] = (
        pd.Timestamp(as_of) - pd.to_datetime(frame.entry, format='%d.%m.%Y', errors='coerce')
    ).dt.days
    frame['headcount'] = np.log1p(pd.to_numeric(frame.headcount, errors='coerce'))
    categories = ['cat', 'sector', 'region']
    for col in categories:
        frame[col] = frame[col].fillna('missing')
        if category_buckets is None:
            count = frame.loc[frame.split.eq('train'), col].value_counts()
            kept = count[count >= 20].index
        else:
            kept = category_buckets[col]
        frame[col] = frame[col].where(frame[col].isin(kept), 'other')
    frame['as_of'] = as_of
    frame['lead'] = (pd.Timestamp(next_publication) - pd.Timestamp(as_of)).days
    frame['tie'] = frame.tie_breaker
    frame['value'] = 1.0

    october = frame.debt_rub.notna()
    november = frame.next_debt_rub.notna()
    appearance = frame.loc[~october].copy()
    appearance['y'] = appearance.next_debt_rub.notna().astype(int)
    eligible_for_growth = october & november if restrict_to_published_pair else october
    growth = frame.loc[eligible_for_growth].copy()
    diff = growth.next_debt_rub - growth.debt_rub
    growth['y'] = diff.gt(.005).astype(int)
    material = growth.copy()
    material['y'] = (diff.ge(99999.995) & diff.ge(growth.debt_rub * .25 - .005)).astype(int)

    base = ['headcount', *categories, 'tenure_days']
    xa = pd.get_dummies(appearance[base], columns=categories, dtype=float)
    xg = log_money(pd.get_dummies(growth[base + TAX_BALANCES], columns=categories, dtype=float))
    train = appearance[appearance.split.eq('train')]
    group = train.groupby(['cat', 'sector']).y.agg(['sum', 'count'])
    rates = ((group['sum'] + 15 * train.y.mean()) / (group['count'] + 15)).to_dict()
    by_sector = pd.Series(
        [rates.get((cat, sector), train.y.mean()) for cat, sector in zip(appearance.cat, appearance.sector)],
        index=appearance.index,
    )
    by_debt = {'Ранжирование по размеру долга в октябре': (growth.debt_rub, False)}
    tasks = [
        ('T001', appearance, xa, {'Частота по категории МСП и отрасли': (by_sector, True)}),
        ('T002 любой рост', growth, xg, by_debt),
        ('T002 существенный рост', material, xg, by_debt),
    ]
    coverage = dict(registry_companies=len(frame), october_listed=int(october.sum()),
                    both_published=int((october & november).sum()))
    return tasks, coverage


def bank_tasks(features, labels):
    data = features.merge(labels, on=['company_id', 'as_of'], validate='one_to_one')
    assert len(data) == len(features) == len(labels)
    assert data.groupby('company_id').split.nunique().max() == 1
    for earlier, later in [('train', 'validation'), ('validation', 'test')]:
        assert data.loc[data.split.eq(earlier), 'labels_available_on'].max() < data.loc[data.split.eq(later), 'as_of'].min()
    early_risk = data.max_days_past_due_asof.ge(30) | data.loan_balance_rub.le(0)
    assert early_risk.eq(data.new_arrears_30plus_90d.isna()).all()
    for date_field in ['financing_need_on', 'new_arrears_30plus_on']:
        valid = data[date_field].notna()
        assert (data.loc[valid, date_field] > data.loc[valid, 'as_of']).all()
        assert (data.loc[valid, date_field] <= data.loc[valid, 'window_end']).all()
    x = log_money(pd.get_dummies(
        data[features.columns].drop(columns=['company_id', 'as_of', 'split']), columns=['role'], dtype=float,
    ))
    results = []
    for task, label, due, value in [
        ('финансирование', 'financing_need_90d', 'financing_need_on', 'financing_need_rub'),
        ('просрочка', 'new_arrears_30plus_90d', 'new_arrears_30plus_on', 'loan_balance_rub'),
    ]:
        df = data[data[label].notna()].copy()
        df['y'] = df[label].astype(int)
        df['lead'] = (pd.to_datetime(df[due]) - pd.to_datetime(df.as_of)).dt.days
        df['value'] = df[value].fillna(0)
        df['tie'] = pd.util.hash_pandas_object(df.company_id, index=False).to_numpy()
        if task == 'финансирование':
            quarter_income = df.annual_income_rub.clip(lower=500000) / 4
            heuristic = (
                (.23 * df.signed_contracts_90d_rub + .30 * df.planned_equipment_rub
                 + df.scheduled_debt_service_90d_rub - df.cash_balance_rub) / quarter_income
                + .18 * df.signed_contracts_90d_count.gt(0) + .20 * df.planned_equipment_rub.gt(0)
            )
        else:
            heuristic = (
                df.max_days_past_due_asof / 25 + .30 * df.fns_debt_disclosed
                + .55 * df.scheduled_debt_service_90d_rub / (df.cash_balance_rub + .18 * df.loan_balance_rub + 1)
                + .45 * df.receivables_cycle_days / 60
            )
        results.append((task, df, x.loc[df.index], {'Экспертная эвристика': (heuristic, False)}))
    return results


def fit_task(task, frame, features, baselines):
    partitions = {stage: frame.loc[frame.split.eq(stage)] for stage in ['train','validation','test']}
    assert all(f.y.nunique() == 2 for f in partitions.values()), task
    train, val = partitions['train'], partitions['validation']
    scores = {}
    for model, estimator in estimators().items():
        estimator.fit(features.loc[train.index], train.y)
        score = estimator.predict_proba(features.loc[frame.index])[:, 1]
        assert np.isfinite(score).all() and (score >= 0).all() and (score <= 1).all(), (task, model)
        scores[model] = (pd.Series(score, index=frame.index), True)
    ordered = sorted(scores, key=lambda k: average_precision_score(val.y, scores[k][0].loc[val.index]), reverse=True)
    probability = pd.DataFrame({name: score for name, (score, _) in scores.items()})
    families = [c for c in probability.columns if c != 'Логистическая регрессия']
    ensembles = {
        'Среднее пяти': probability.mean(axis=1),
        'Среднее четырёх бустингов': probability[families].mean(axis=1),
        'Среднее двух лидеров валидации': probability[ordered[:2]].mean(axis=1),
    }
    preferred_blend = max(ensembles, key=lambda k: average_precision_score(val.y, ensembles[k].loc[val.index]))
    candidates = {'Частота в обучении': (pd.Series(train.y.mean(), index=frame.index), True),
                  **baselines, **scores, **{k: (s, True) for k, s in ensembles.items()}}
    rows = []
    for name, (score, proba) in candidates.items():
        kind = 'ансамбль' if name in ensembles else 'ML' if name in scores else 'ориентир'
        for stage in ['validation', 'test']:
            block = partitions[stage]
            values = queue_metrics(block, score.loc[block.index], proba)
            rows.append(dict(target=task, model=name, fold=stage, kind=kind, **values))
    data = pd.DataFrame(rows)
    test = data.loc[data.fold.eq('test')]
    selected = dict(target=task, chosen_on_validation=ordered[0],
                    best_test_ap=test.loc[test.kind.eq('ML')].nlargest(1,'ap').iloc[0].model,
                    best_test_queue=test.loc[test.kind.eq('ML')].nlargest(1,'hits10').iloc[0].model,
                    blend_chosen_on_validation=preferred_blend,
                    components_top_two=' + '.join(ordered[:2]))
    return data, selected
