"""Experimental company ranking from dated evidence and the PSB early-signals bundle."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
import json
import logging
import math
import os
from pathlib import Path
import re
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from backend.app.domain.models import MSK, iso_day, signature

router = APIRouter(prefix='/api/v1/radar', tags=['Experimental priority'])
log = logging.getLogger(__name__)
inference_lock = Lock()

TriggerId = Annotated[str, Field(pattern=r'^T(?:00[1-9]|0[1-9][0-9]|10[0-9]|11[0-3])$')]
EvidenceId = Annotated[str, Field(min_length=1, max_length=250)]
FactKey = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')]


class InputModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class ScoringFeatures(InputModel):
    company_age_years: float | None = None
    annual_revenue_rub: float | None = None
    revenue_yoy: float | None = None
    tax_debt_to_revenue: float | None = None
    current_ratio: float | None = None
    orders_yoy: float | None = None
    employees_yoy: float | None = None
    open_project_count: float | None = None
    own_funds_share: float | None = None
    budget_gap_share: float | None = None


class Observation(InputModel):
    trigger_id: TriggerId
    verified: bool = False
    event_date: date
    available_at: date
    origin_id: EvidenceId | None = None
    project_id: EvidenceId | None = None


class NewsItem(InputModel):
    text: str = Field(min_length=1, max_length=20_000)
    published_at: date
    available_at: date
    origin_id: EvidenceId | None = None
    project_id: EvidenceId | None = None


class SourceFact(InputModel):
    event_type: FactKey
    company_id: EvidenceId
    event_date: date
    available_at: date
    origin_id: EvidenceId
    project_id: EvidenceId | None = None
    verified: bool = False
    fields: dict[FactKey, str | int | float | bool] = Field(default_factory=dict, max_length=60)


class ScoringCase(InputModel):
    company_id: EvidenceId
    as_of: date
    identity_verified: bool = False
    provenance: EvidenceId | None = None
    sector: Literal['robotics', 'automation', 'components', 'service', 'medtech', 'other'] = 'other'
    features: ScoringFeatures = Field(default_factory=ScoringFeatures)
    covered_triggers: list[TriggerId] = Field(default_factory=list, max_length=113)
    observations: list[Observation] = Field(default_factory=list, max_length=500)
    news: list[NewsItem] = Field(default_factory=list, max_length=30)
    facts: list[SourceFact] = Field(default_factory=list, max_length=500)
    covered_event_types: list[FactKey] = Field(default_factory=list, max_length=200)
    funding_already_confirmed: bool = False


@lru_cache(maxsize=1)
def load_scorer(directory: str):
    from psb_signals.score import Scorer

    return Scorer(Path(directory))


def scoring_directory() -> str:
    bundle = os.getenv('RADAR_SCORING_DIR')
    if not bundle:
        raise HTTPException(503, 'Экспериментальный скоринг не настроен')
    return bundle


@contextmanager
def scorer_session(directory: str):
    with inference_lock:
        try:
            scorer = load_scorer(directory)
        except Exception as exc:
            log.error('Could not load the configured early-signals bundle (%s)', type(exc).__name__)
            raise HTTPException(503, 'Пакет экспериментального скоринга недоступен') from exc
        try:
            yield scorer
        except (OSError, ValueError) as exc:
            log.error('Could not evaluate the scoring case (%s)', type(exc).__name__)
            raise HTTPException(503, 'Данные каталога скоринга недоступны') from exc


def calculate(case: ScoringCase, directory: str, provenance: str):
    payload = case.model_dump(mode='json', exclude_none=True)
    payload['provenance'] = provenance
    with scorer_session(directory) as scorer:
        result = scorer.score(payload)

    if case.provenance is not None:
        result['input_provenance'] = case.provenance
    for priority in result['priority'].values():
        available = priority['has_data']
        priority['status'] = 'experimental' if available else 'insufficient_data'
        if not available:
            priority['score_1_100'] = None
    return result


@router.post('/priority/preview')
def preview_priority(case: ScoringCase, directory: str = Depends(scoring_directory)):
    """Evaluate an explicitly supplied scenario without saving it or updating the radar queue."""
    return calculate(case, directory, 'submitted_preview')


@router.get('/priority/catalog')
def scoring_catalog(directory: str = Depends(scoring_directory)):
    with scorer_session(directory) as scorer:
        return scorer.catalog()


# The MVP product catalog and the ML catalog use different definitions for some IDs.
OBSERVATIONS = {
    'tax_debt_appeared': 'T001',        # Both full releases were checked for this INN.
    'tax_debt_change': 'T002',          # Two published balances with a positive increase.
    'contract_signed': 'T052',          # MVP verifies industrial scope, supplier INN and execution stage.
    'grant_support': 'T096',            # FNS record explicitly classified as subsidies and grants.
}
FACT_TYPES = {kind: 'project_contract_signed' if kind == 'contract_signed' else kind for kind in OBSERVATIONS}
AMOUNT_FIELDS = {
    'tax_debt_appeared': {'amount_rub': 'Сумма на дату среза'},
    'tax_debt_change': {'amount_rub': 'Сумма на дату среза', 'increase_rub': 'Изменение'},
    'contract_signed': {'amount_rub': 'Цена контракта'},
    'grant_support': {},
}


def _rubles(value):
    if not isinstance(value, str):
        return None
    normalized = ''.join(value.split())
    if not re.fullmatch(r'[+-]?\d+(?:[.,]\d{1,2})?₽', normalized):
        return None
    amount = float(normalized.removesuffix('₽').replace(',', '.'))
    return amount if math.isfinite(amount) else None


def normalized_fact(card, observation):
    kind = card['event_type']
    display = {row['label']: row['value'] for row in card['display_facts']}
    fields = {}
    for field, label in AMOUNT_FIELDS[kind].items():
        if (amount := _rubles(display.get(label))) is not None:
            fields[field] = amount
    if kind == 'contract_signed' and display.get('Роль') == 'Поставщик':
        fields['company_role'] = 'supplier'
    return SourceFact(event_type=FACT_TYPES[kind], company_id=card['inn'], event_date=observation.event_date,
                      available_at=observation.available_at, origin_id=observation.origin_id,
                      project_id=observation.project_id, verified=observation.verified, fields=fields)


def matched_observation(card, today):
    trigger_id = OBSERVATIONS.get(card['event_type'])
    if not trigger_id or card['lane'] != 'ready' or card['modality'] != 'fact':
        return None
    if trigger_id == 'T052' and (not card['action'] or card['action']['rule']['id'] != 'T052'):
        return None
    published = iso_day(card['source']['published_at'])
    event_day = published if trigger_id != 'T096' else iso_day(card['period']) or published
    if not published or not event_day:
        return None
    event_date = date.fromisoformat(event_day)
    observed = datetime.fromisoformat(card['observed_at']).astimezone(MSK).date()
    # Do not backdate the evidence to a day before both publication and local availability.
    available_at = max(date.fromisoformat(published), observed, event_date)
    if available_at > today or not 0 <= (today - event_date).days <= 90:
        return None
    source = card['source']
    source_url = source.get('release_url') or source.get('record_url') or source['url']
    origin = card['id'] if trigger_id == 'T096' else source_url
    return Observation(
        trigger_id=trigger_id, verified=True, event_date=event_date, available_at=available_at,
        origin_id=f'source:{signature(origin)}',
    )


@router.get('/priority/coverage')
def coverage(request: Request):
    store = request.app.state.store
    today = datetime.now(MSK).date()
    companies = {inn: company for inn, company in store.companies().items() if company.active}
    matched = {inn: set() for inn in companies}
    rules, base_count = (), 113
    directory = os.getenv('RADAR_SCORING_DIR')
    if directory and (Path(directory) / 'models' / 'compact.joblib').is_file():
        with scorer_session(directory) as scorer:
            rules, base_count = scorer.manual_rules(), len(scorer.base_ids)
    rules_by_type = {}
    for rule in rules:
        rules_by_type.setdefault(rule.event_type, []).append(rule)
    for card in store.events(since=(today - timedelta(days=90)).isoformat()):
        if card['inn'] in matched and (observation := matched_observation(card, today)):
            matched[card['inn']].add(observation.trigger_id)
            if selected := rules_by_type.get(FACT_TYPES[card['event_type']]):
                from psb_signals.manual import case_with_rules

                fact = normalized_fact(card, observation)
                case = {'company_id': fact.company_id, 'as_of': today.isoformat(), 'identity_verified': True,
                        'facts': [fact.model_dump(mode='json', exclude_none=True)]}
                matched[card['inn']].update(row['trigger_id'] for row in case_with_rules(case, selected)['observations'])
    manual_mappings = {rule.id for rule in rules if rule.event_type in FACT_TYPES.values()}
    return {
        'as_of': today,
        'companies': [{'inn': inn, 'name': company.name, 'covered_triggers': sorted(matched[inn])}
                      for inn, company in sorted(companies.items(), key=lambda entry: entry[1].name)],
        'mapped_triggers': sorted(set(OBSERVATIONS.values()) | manual_mappings),
        'catalog_size': base_count + len(rules),
    }


@router.get('/companies/{inn}/priority')
def company_priority(inn: str, request: Request, directory: str = Depends(scoring_directory)):
    store = request.app.state.store
    company = store.companies().get(inn)
    if company is None:
        raise HTTPException(404, 'Компания отсутствует в справочнике пилота')
    today = datetime.now(MSK).date()
    cards = store.events(since=(today - timedelta(days=90)).isoformat(), inn=inn) if company.active else []
    matches = [(card, obs) for card in cards if (obs := matched_observation(card, today))]
    case = ScoringCase(company_id=inn, as_of=today, sector='robotics', identity_verified=company.active,
                       observations=[obs for _, obs in matches],
                       facts=[normalized_fact(card, obs) for card, obs in matches])
    result = calculate(case, directory, 'mvp_source_observations')
    result['evidence'] = [
        {'event_id': card['id'], 'trigger_id': obs.trigger_id, 'title': card['title'],
         'source_url': card['source']['url'], 'event_date': obs.event_date}
        for card, obs in matches
    ]
    sources = {(obs.origin_id, obs.event_date.isoformat()): card for card, obs in matches}
    for item in result.get('rule_evidence', ()):
        if card := sources.get((item['origin_id'], item['event_date'])):
            evidence = {'event_id': card['id'], 'trigger_id': item['trigger_id'], 'title': card['title'],
                        'source_url': card['source']['url'], 'event_date': item['event_date']}
            if evidence not in result['evidence']:
                result['evidence'].append(evidence)
    return result


@lru_cache(maxsize=1)
def demo_cases(directory: str):
    try:
        path = Path(directory) / 'examples' / 'demo_cases.json'
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise HTTPException(503, 'Файл демонстрационных сценариев недоступен') from exc


@router.get('/priority/demos')
def demos(directory: str = Depends(scoring_directory)):
    return [{'id': index, 'title': row['scenario']} for index, row in enumerate(demo_cases(directory))]


@router.get('/priority/demos/{index}')
def demo(index: int, directory: str = Depends(scoring_directory)):
    cases = demo_cases(directory)
    if not 0 <= index < len(cases):
        raise HTTPException(404, 'Сценарий не найден')
    row = cases[index]
    result = calculate(ScoringCase.model_validate(row['input']), directory, 'synthetic_demo')
    result['title'] = row['scenario']
    return result
