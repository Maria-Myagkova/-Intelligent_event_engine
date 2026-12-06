"""Regenerate the inference snapshot and verify it against the executed notebook."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from radar_ml.followup import forward_protocol

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
RESULTS = ROOT / 'results'
TARGETS = {'T001': 'appearance', 'T002 существенный рост': 'material_growth'}


def main():
    manifest = json.loads((DATA / 'manifest.json').read_text(encoding='utf-8'))
    for name, digest in manifest['files'].items():
        if sha256((DATA / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'Входные данные отличаются от ноутбука: {name}')
    releases = json.loads((DATA / 'fns_release_check.json').read_text(encoding='utf-8'))
    history = pd.read_csv(DATA / 'fns_cohort.csv.gz', dtype=dict.fromkeys(('cat', 'entry', 'sector', 'region'), str),
                          float_precision='round_trip')
    november = pd.read_csv(DATA / 'fns_november_features.csv.gz', float_precision='round_trip')
    output = ROOT / 'runtime'
    output.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='radar-ml-', dir=ROOT) as folder:
        staging = Path(folder)

        def save(name, estimator, features, tie):
            if key := TARGETS.get(name):
                estimator.save_model(str(staging / f'{key}.cbm'), format='cbm')
                np.savez_compressed(staging / f'{key}.npz', features=features.to_numpy(dtype=float),
                                    companies=features.index.to_numpy(dtype=str), tie=tie.to_numpy(dtype=np.int64))

        results, scores, _, _, _ = forward_protocol(history, november, manifest['fns'], releases, save_snapshot=save)
        verified = pd.read_csv(RESULTS / 'fns_next_frozen_scores.csv.gz', float_precision='round_trip')
        pd.testing.assert_frame_equal(scores.reset_index(drop=True), verified, check_exact=False, rtol=0, atol=1e-10)
        comparison = pd.read_csv(RESULTS / 'fns_full_queue.csv')
        pd.testing.assert_frame_equal(results, comparison.fillna({'baseline_detail': ''}), check_exact=False, rtol=0, atol=1e-10)
        fns = results.loc[results.target.eq('T002 существенный рост')].set_index('model')
        before, after = fns.loc['Простое правило'], fns.loc['CatBoost']
        stages = pd.read_csv(RESULTS / 'rare_stage_summary.csv')
        first = stages.loc[stages.test.eq('первичный тест')].set_index('model')
        baseline, strict = first.loc['Логрег +102'], first.loc['Логрег + проверка подтверждения']
        overview = {
            'fns': {
                'historical_from': manifest['fns']['as_of'],
                'historical_to': manifest['fns']['next_publication'],
                'checks': int(after.queue10), 'baseline_hits': int(before.hits10), 'model_hits': int(after.hits10),
                'positives': int(after.positives), 'as_of': releases['latest_usable_publication'],
                'target_release': releases['next_requested_publication'],
                'source_url': releases['source_catalog'],
            },
            'publications': {
                'count': int(strict.n), 'rare_count': manifest['rare_publication_holdout']['rows'],
                'unconfirmed': int(strict.not_confirmed_count), 'before': int(baseline.false_confirmation),
                'after': int(strict.false_confirmation), 'manual_review': int(strict.manual_review),
            },
        }
        (staging / 'overview.json').write_text(json.dumps(overview, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        for path in staging.iterdir():
            path.replace(output / path.name)
    print('Снимок и параметры моделей сверены с результатами ноутбука')


if __name__ == '__main__':
    main()
