"""Read-only replay of archived synthetic company snapshots."""

import csv
from dataclasses import dataclass, fields
from datetime import date
from functools import lru_cache
import gzip
import json
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.services.portfolio import archive_cutoffs, archive_portfolio
from backend.app.api.routes.priority import scorer_session, scoring_directory

if TYPE_CHECKING:
    from psb_signals.panel import Panel

router = APIRouter(prefix='/api/v1/radar/priority/synthetic', tags=['Synthetic dataset'])


@dataclass(frozen=True)
class Dataset:
    panel: 'Panel'
    companies: dict[str, int]
    cohorts: tuple[str, ...]
    sectors: tuple[str, ...]
    feature_names: tuple[str, ...]
    trigger_ids: tuple[str, ...]
    archived_scores: dict[str, dict[str, int | None]]

    def company(self, company_id, index):
        return {
            'company_id': company_id,
            'as_of': date.fromordinal(int(self.panel.cutoff[index])).isoformat(),
            'cohort': self.cohorts[self.panel.split[index]],
            'sector': self.sectors[self.panel.sector[index]],
            'archived_scores': self.archived_scores.get(company_id),
        }


@lru_cache(maxsize=1)
def load_dataset(directory: str):
    import numpy as np
    from psb_signals.panel import FIELDS, SECTORS, SPLITS, Panel

    root = Path(directory)
    with np.load(root / 'data' / 'point_in_time_inputs.npz', allow_pickle=False) as data:
        if data['provenance'].item() != 'synthetic':
            raise ValueError('The company snapshots must be synthetic')
        panel = Panel(**{field.name: data[field.name] for field in fields(Panel)})
        cohorts = tuple(data['split_names'].tolist())
        sectors = tuple(data['sector_names'].tolist())
        feature_names = tuple(data['feature_names'].tolist())
        trigger_ids = tuple(data['trigger_ids'].tolist())
    companies = {name: index for index, name in enumerate(panel.company.tolist())}
    if (cohorts != SPLITS or sectors != SECTORS or feature_names != FIELDS
            or len(companies) != len(panel.company)):
        raise ValueError('The bundle does not match the scoring feature contract')
    with (root / 'results' / 'test_company_scores.csv').open(encoding='utf-8-sig', newline='') as stream:
        archived = {}
        for row in csv.DictReader(stream):
            company_id = row['company_id']
            if (row['provenance'] != 'synthetic' or company_id in archived
                    or cohorts[panel.split[companies[company_id]]] != 'test'):
                raise ValueError('The archived scores must refer to unique synthetic test rows')
            scores = {}
            for route in ('opportunity', 'risk'):
                value = row[f'{route}_score_1_100']
                scores[route] = int(value) if value else None
            archived[company_id] = scores
    return Dataset(panel, companies, cohorts, sectors, feature_names, trigger_ids, archived)


def get_dataset(directory: str):
    try:
        return load_dataset(directory)
    except (OSError, KeyError, ValueError, ImportError) as exc:
        raise HTTPException(503, 'Синтетический датасет из пакета недоступен') from exc


@router.get('')
def companies(
    directory: Annotated[str, Depends(scoring_directory)],
    cohort: str | None = None,
    query: Annotated[str, Query(max_length=32)] = '',
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    dataset = get_dataset(directory)
    if cohort is not None and cohort not in dataset.cohorts:
        raise HTTPException(422, 'Неизвестная выборка')
    cohort_index = dataset.cohorts.index(cohort) if cohort else None
    term = query.strip().upper()
    matching = [
        (company_id, index) for company_id, index in dataset.companies.items()
        if term in company_id and (cohort_index is None or dataset.panel.split[index] == cohort_index)
    ]
    return {
        'provenance': 'synthetic_dataset', 'total': len(matching),
        'dataset_size': len(dataset.companies), 'archived_scores_count': len(dataset.archived_scores),
        'cohorts': dataset.cohorts,
        'items': [dataset.company(company_id, index) for company_id, index in matching[offset:offset + limit]],
    }


def predict_snapshot(dataset: Dataset, index: int, directory: str):
    import numpy as np
    from psb_signals.compact import route_trigger_mask
    from psb_signals.panel import Panel

    panel = Panel(**{field.name: getattr(dataset.panel, field.name)[index:index + 1] for field in fields(Panel)})
    with scorer_session(directory) as scorer:
        if scorer.base_ids != dataset.trigger_ids:
            raise HTTPException(503, 'Каталог датасета не совпадает с пакетом моделей')
        prediction = scorer.score_panel(panel)
        scores, states = prediction['scores'][0], prediction['statuses'][0]
        available = prediction['available'][0]
        return {
            'model_count': scorer.model_count,
            'priority': {
                route: {
                    'score_1_100': int(result['score'][0])
                    if available[route_trigger_mask(scorer.triggers, route)].any() else None,
                }
                for route, result in prediction['priorities'].items()
            },
            'triggers': [{
                'trigger_id': trigger.id, 'name': trigger.name, 'status': str(states[i]),
                'score_1_100': int(scores[i]) if available[i] else None,
                'forecast_model': scorer.forecast_name,
            } for i, trigger in enumerate(scorer.triggers)],
            'features': {
                name: float(value) if np.isfinite(value) else None
                for name, value in zip(dataset.feature_names, panel.fields[0], strict=True)
            },
        }


@lru_cache(maxsize=1)
def replay_context(directory: str):
    import numpy as np

    root = Path(directory)
    with np.load(root / 'data' / 'future_outcomes.npz', allow_pickle=False) as data:
        if data['provenance'].item() != 'synthetic':
            raise ValueError('The outcome labels must be synthetic')
        outcomes = {key: data[key] for key in ('company', 'cutoff', 'financing_need_day', 'adverse_event_day')}
    news = {}
    with gzip.open(root / 'data' / 'news_stream.jsonl.gz', 'rt', encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['provenance'] != 'synthetic':
                raise ValueError('The sample news must be synthetic')
            news.setdefault(row['company_id'], []).append(row)
    return outcomes, news


@router.get('/{company_id}/products')
def company_products(company_id: str, directory: Annotated[str, Depends(scoring_directory)]):
    dataset = get_dataset(directory)
    if (index := dataset.companies.get(company_id.upper())) is None:
        raise HTTPException(404, 'Учебная компания не найдена')

    from psb_signals.compact import forecast_panel
    from psb_signals.panel import Panel, feature_context

    panel = Panel(**{field.name: getattr(dataset.panel, field.name)[index:index + 1] for field in fields(Panel)})
    with scorer_session(directory) as scorer:
        if scorer.base_ids != dataset.trigger_ids:
            raise HTTPException(503, 'Каталог датасета не совпадает с пакетом моделей')
        scores = forecast_panel(scorer.forecast, panel, feature_context(panel), scorer.triggers)[0]
        cutoffs = archive_cutoffs(directory)
        if set(cutoffs) != set(scorer.base_ids) or any(not 0 < value <= 1 for value in cutoffs.values()):
            raise ValueError('The product forecast thresholds do not match the model catalog')
        return archive_portfolio(panel, 0, scorer.triggers, scores, cutoffs)


@router.get('/{company_id}')
def snapshot(company_id: str, directory: Annotated[str, Depends(scoring_directory)]):
    dataset = get_dataset(directory)
    index = dataset.companies.get(company_id)
    if index is None:
        raise HTTPException(404, 'Синтетическая компания не найдена')
    company = dataset.company(company_id, index)
    prediction = predict_snapshot(dataset, index, directory)
    try:
        outcomes, news = replay_context(directory)
        if outcomes['company'][index] != company_id or outcomes['cutoff'][index] != dataset.panel.cutoff[index]:
            raise ValueError('The outcome rows do not match the company snapshots')
        actual = {
            'financing_need_day': int(outcomes['financing_need_day'][index]),
            'adverse_event_day': int(outcomes['adverse_event_day'][index]),
        }
        published_news = [
            {key: item[key] for key in ('document_id', 'text', 'published_at', 'available_at')}
            for item in news.get(company_id, ())
            if max(item['published_at'], item['available_at']) <= company['as_of']
        ]
    except (OSError, KeyError, IndexError, ValueError) as exc:
        raise HTTPException(503, 'Разметка синтетического датасета недоступна') from exc
    return {**company, **prediction, 'provenance': 'synthetic_dataset',
            'news': published_news, 'simulated_outcomes': actual}
