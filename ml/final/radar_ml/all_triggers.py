"""Re-evaluate the deployed shared forecast across the full trigger catalog."""

from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import joblib
import numpy as np
import pandas as pd


def load_catalog_panel(ml_dir):
    compact = ml_dir / 'compact-signals'
    package_path = str(compact.resolve())
    if package_path not in sys.path:
        sys.path.insert(0, package_path)
    from psb_signals.catalog import read_catalog
    from psb_signals.panel import SPLITS
    from psb_signals.train_compact import load_panel_files

    triggers = read_catalog(compact / 'data' / 'trigger_catalog.csv')
    ids = tuple(trigger.id for trigger in triggers)
    if ids != tuple(f'T{i:03}' for i in range(1, 114)):
        raise ValueError('Ожидается полный каталог T001–T113 в исходном порядке')
    # Only load the versioned model bundled with this repository.
    saved = joblib.load(compact / 'models' / 'compact.joblib')
    if tuple(saved['base_ids']) != ids or saved['forecast_name'] != 'shared_lightgbm':
        raise ValueError('Модель и каталог относятся к разным версиям')
    with ZipFile(ml_dir / 'early-signals' / 'PSB_early_signals.zip') as archive:
        panel, outcomes = load_panel_files(BytesIO(archive.read('data/point_in_time_inputs.npz')),
                                           BytesIO(archive.read('data/future_outcomes.npz')), triggers)
    if len(set(panel.company)) != len(panel.company) or set(panel.split) != set(range(len(SPLITS))):
        raise ValueError('В контрольных выборках встречаются повторы компаний или пропущенные части')
    if outcomes.triggers.shape != (len(panel.company), len(ids)) or np.any(
        (outcomes.triggers < 0) | (outcomes.triggers > np.array([t.horizon_days for t in triggers]))
    ):
        raise ValueError('Разметка исходов выходит за пределы горизонта каталога')
    return triggers, saved['forecast'], panel, outcomes


def evaluate_catalog(ml_dir, pilot_audit, fns_history):
    triggers, forecast, panel, outcomes = load_catalog_panel(ml_dir)
    from psb_signals.catalog import FAMILY_NAMES
    from psb_signals.compact import forecast_panel, precision_and_f1
    from psb_signals.modeling import evaluate
    from psb_signals.panel import SPLITS, feature_context

    records = []
    cache = feature_context(panel)
    for phase in ('test', 'stress'):
        mask = panel.split == SPLITS.index(phase)
        days = outcomes.triggers[mask]
        for model, estimator in [('LightGBM', forecast), ('Правило', None)]:
            scores = forecast_panel(estimator, panel, cache, triggers, mask)
            if scores.shape != days.shape or not np.isfinite(scores).all():
                raise ValueError('Получены неполные оценки по каталогу')
            for i, trigger in enumerate(triggers):
                truth = days[:, i] > 0
                rank5 = precision_and_f1(truth, scores[:, i], days[:, i])
                rank10 = evaluate(truth, scores[:, i], budget=.10)
                records.append({
                    'phase': phase, 'model': model, 'trigger_id': trigger.id, 'family': trigger.family,
                    'n': rank5['n'], 'positive': rank5['positive'], 'prevalence': rank5['prevalence'],
                    'coverage_n': int(panel.coverage[mask, i].sum()),
                    'ap': rank5['ap'], 'brier': rank5['brier'], 'checks_at_5pct': rank5['budget_n'],
                    'hits_at_5pct': rank5['positive_in_budget'], 'precision_at_5pct': rank5['precision_at_5pct'],
                    'recall_at_5pct': rank5['recall_at_5pct'], 'f1_at_5pct': rank5['f1_at_5pct'],
                    'checks_at_10pct': rank10['budget_n'], 'hits_at_10pct': rank10['positive_in_budget'],
                    'precision_at_10pct': rank10['precision_at_5pct'], 'recall_at_10pct': rank10['recall_at_5pct'],
                    'median_lead_days_at_5pct': rank5['median_lead_days'],
                })
    metrics = pd.DataFrame(records)
    group_cols = ['ap', 'precision_at_5pct', 'recall_at_5pct', 'f1_at_5pct', 'precision_at_10pct']
    summary = metrics.groupby(['phase', 'model'], as_index=False)[group_cols].mean()
    recorded = pd.read_csv(ml_dir / 'compact-signals' / 'results' / 'forecast_comparison.csv')
    replay = summary[summary.model.eq('LightGBM')].set_index('phase').loc[['test', 'stress']]
    expected = recorded[recorded.architecture.eq('compact')].set_index('phase').loc[['test', 'stress']]
    common = ['ap', 'precision_at_5pct', 'f1_at_5pct']
    np.testing.assert_allclose(replay[common], expected[common], atol=1e-10, rtol=0)

    inventory = pd.DataFrame([{
        'trigger_id': t.id, 'name': t.name, 'family': FAMILY_NAMES[t.family], 'horizon_days': t.horizon_days,
        'public_source_connected': t.id in pilot_audit['mapped_triggers'],
        'matched_events_in_pilot': pilot_audit['matching_events_by_trigger'].get(t.id, 0),
    } for t in triggers])
    # Historic T001 and substantial T002 are the only comparable public forecast targets.
    real = fns_history.loc[fns_history.model.eq('CatBoost') & fns_history.target.isin(['T001', 'T002 существенный рост']),
                           ['target', 'n', 'ap', 'p10']].copy()
    real['trigger_id'] = real.target.str.split().str[0]
    real = real.drop(columns='target').rename(columns={'n': 'public_test_n', 'ap': 'public_ap', 'p10': 'public_precision_at_10pct'})
    inventory = inventory.merge(real, how='left', on='trigger_id', validate='one_to_one')
    scenario_test = metrics.loc[metrics.phase.eq('test') & metrics.model.eq('LightGBM'),
                                ['trigger_id', 'n', 'positive', 'ap', 'precision_at_5pct']]
    inventory = inventory.merge(scenario_test, how='left', on='trigger_id', validate='one_to_one')
    return inventory, metrics, summary


def write_catalog_results(inventory, metrics, summary, results, runtime=None):
    for name, frame in [('trigger_catalog_coverage', inventory), ('trigger_metrics', metrics), ('trigger_benchmark', summary)]:
        frame.to_csv(results / f'{name}.csv', index=False, encoding='utf-8-sig')
    if runtime is not None:
        payload = {'forecast_model': 'LightGBM', 'dataset': 'scenario', 'target_count': len(inventory),
                   'items': json.loads(inventory.to_json(orient='records', force_ascii=False))}
        (runtime / 'trigger_benchmark.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    root = Path(__file__).resolve().parents[1]
    pilot = json.loads((root / 'data' / 'trigger_audit.json').read_text(encoding='utf-8'))
    fns = pd.read_csv(root / 'results' / 'fns_full_queue.csv', float_precision='round_trip')
    frames = evaluate_catalog(root.parent, pilot, fns)
    write_catalog_results(*frames, root / 'results', root / 'runtime')
    print(frames[-1].to_string(index=False))


if __name__ == '__main__':
    main()
