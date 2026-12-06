"""Read-only inference from the checked ML experiments."""

from functools import lru_cache
import json
from math import ceil
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

router = APIRouter(prefix='/api/v1/radar/ml', tags=['ML'])
PACKAGE = Path(__file__).resolve().parents[2] / 'ml' / 'final'
TaxTarget = Literal['appearance', 'material_growth']


class Publication(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
    excerpt: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1600)] = ''


@lru_cache(maxsize=1)
def overview():
    try:
        return json.loads((PACKAGE / 'runtime' / 'overview.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise HTTPException(503, 'Сводка проверки моделей недоступна') from exc


@router.get('/benchmark')
def benchmark():
    return overview()


@router.get('/trigger-benchmark', response_class=FileResponse)
def trigger_benchmark():
    report = PACKAGE / 'runtime' / 'trigger_benchmark.json'
    if not report.is_file():
        raise HTTPException(503, 'Отчёт по триггерам недоступен')
    return FileResponse(report, media_type='application/json')


@lru_cache(maxsize=2)
def scored_tax_queue(target: TaxTarget):
    from catboost import CatBoostClassifier, CatBoostError
    import numpy as np

    path = PACKAGE / 'runtime'
    try:
        with np.load(path / f'{target}.npz', allow_pickle=False) as snapshot:
            companies = snapshot['companies']
            features = snapshot['features']
            tie = snapshot['tie']
        model = CatBoostClassifier().load_model(str(path / f'{target}.cbm'), format='cbm')
        scores = model.predict_proba(features, thread_count=2)[:, 1]
        if not (len(companies) == len(tie) == len(scores) and np.isfinite(scores).all()):
            raise ValueError('Invalid forecast snapshot')
    except (OSError, ValueError, KeyError, CatBoostError) as exc:
        raise HTTPException(503, 'Налоговая очередь временно недоступна') from exc
    positions = np.lexsort((tie, -scores))[:ceil(len(companies) / 10)]
    rows = tuple({'rank': rank, 'company_id': str(companies[index]), 'score': float(scores[index])}
                 for rank, index in enumerate(positions, 1))
    return len(companies), rows


@router.get('/fns-queue')
def fns_queue(target: TaxTarget = 'material_growth', offset: int = Query(0, ge=0),
              limit: int = Query(10, ge=1, le=50)):
    dates = overview()['fns']
    eligible, queue = scored_tax_queue(target)
    return {
        'target': target, 'as_of': dates['as_of'], 'target_release': dates['target_release'],
        'source_url': dates['source_url'], 'eligible': eligible, 'total': len(queue),
        'items': queue[offset:offset+limit],
    }


@lru_cache(maxsize=1)
def publication_classifier():
    import pandas as pd
    from ml.final.radar_ml.stages import fit_publication_classifier

    try:
        market = pd.read_csv(PACKAGE / 'data' / 'market_text_examples.csv')
        return fit_publication_classifier(market)
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(503, 'Модель распознавания событий недоступна') from exc


@router.post('/publication')
def classify_publication(publication: Publication):
    from ml.final.radar_ml.stages import REVIEW, confirmation_guard
    from ml.final.radar_ml.text import normalize

    title, excerpt = publication.title, publication.excerpt
    candidate = str(publication_classifier().predict([normalize(f'{title}. {excerpt}')])[0])
    return {'candidate': candidate, 'requires_review': confirmation_guard(candidate, title, excerpt) == REVIEW}
