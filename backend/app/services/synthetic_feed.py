"""Project archived observations into ordinary radar cards without modifying the live store."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import HTTPException

from backend.app.domain.models import Company, Event, MSK
from backend.app.services.recommendations import action
from backend.app.repositories.store import card
from backend.app.api.routes.synthetic import Dataset, get_dataset

if TYPE_CHECKING:
    import numpy as np
    from psb_signals.catalog import Trigger

# These rules have equivalent source conditions in the MVP and in the experimental catalog.
MVP_KINDS = {'T001': 'tax_debt', 'T002': 'tax_debt_change', 'T052': 'contract_signed'}
EVENT_PREFIX = 'synthetic'


@dataclass(frozen=True)
class SyntheticFeed:
    dataset: Dataset
    catalog: list['Trigger']
    companies: 'np.ndarray'
    triggers: 'np.ndarray'
    days: 'np.ndarray'
    confirmed: 'np.ndarray'
    actionable: 'np.ndarray'
    as_of: date

    def event(self, row, column):
        panel = self.dataset.panel
        cutoff = date.fromordinal(int(panel.cutoff[row])).isoformat()
        age = int(panel.age[row, column])
        occurred = date.fromordinal(int(panel.cutoff[row]) - age).isoformat()
        company_id = str(panel.company[row])
        trigger = self.catalog[column]
        confirmed = panel.quality[row, column] >= .8 and panel.origin[row, column] > 0
        company = Company(company_id, company_id, 'Синтетическая компания', (), '', '', True)
        evidence = {
            'Дата модельного среза': cutoff, 'Дата наблюдения': occurred,
            'Выборка': self.dataset.cohorts[panel.split[row]],
            'Источник записи': 'point_in_time_inputs.npz',
        }
        event = Event(
            key=f'{EVENT_PREFIX}:{company_id}:{trigger.id}',
            kind=MVP_KINDS.get(trigger.id, 'synthetic_observation'),
            title=trigger.name,
            description=f'{trigger.name}. Событие из синтетических наблюдений на дату модельного среза.',
            source='Синтетический датасет', url='', published=occurred, occurred=occurred,
            stage='fact' if confirmed else 'review', company=company,
            notes=[] if confirmed else ['В архиве наблюдение помечено как кандидат.'],
            facts=evidence, method='Сохранённое наблюдение из модельного архива',
        )
        result = card(event, cutoff, {}, today=self.as_of)
        result.update(
            trigger_id=trigger.id, inn=None, synthetic_company_id=company_id, provenance='synthetic_dataset',
            identity={'status': 'synthetic', 'company': {'name': company_id}, 'evidence': []},
            display_facts=[{'label': name, 'value': value} for name, value in evidence.items()],
        )
        if confirmed and trigger.id == 'T052' and not (result['action'] or {}).get('products'):
            from backend.app.services.product_signals import CONTRACT, product_options
            reason = 'Подтверждённое наблюдение о контракте в модельном архиве.'
            result['action'] = action(trigger.id, trigger.name, reason,
                                      'Проверить график оплаты и расходы до приёмки.',
                                      product_options((CONTRACT,), reason))
        if confirmed and trigger.route in ('risk', 'opportunity') and not result['action']:
            risk = trigger.route == 'risk'
            label = 'Проверить риск компании' if risk else 'Проверить потребность в финансировании'
            generated = action(
                trigger.id, trigger.name, 'Подтверждённое наблюдение в модельном архиве.',
                f'{label} в учебном сценарии.', risk=risk,
            )
            generated['rule']['product'] = label
            result['action'] = generated
        return result

    def detail(self, key: str):
        parts = key.split(':')
        if len(parts) != 3 or parts[0] != EVENT_PREFIX:
            return None
        row = self.dataset.companies.get(parts[1])
        if row is None or parts[2] not in self.dataset.trigger_ids:
            return None
        column = self.dataset.trigger_ids.index(parts[2])
        if not 0 <= self.dataset.panel.age[row, column] <= 90:
            return None
        return self.event(row, column)

    def select(self, *, lane, event_type, signals, since, until, query):
        import numpy as np

        selected = np.ones(len(self.days), dtype=bool)
        if lane == 'ready':
            selected &= self.confirmed
        elif lane == 'review':
            selected &= ~self.confirmed
        elif lane:
            return np.array([], dtype=int)
        if signals:
            selected &= self.actionable
        if since:
            selected &= self.days >= day_bound(since)
        if until:
            selected &= self.days < day_bound(until)
        if event_type:
            kinds = np.array([MVP_KINDS.get(trigger.id, 'synthetic_observation') for trigger in self.catalog])
            selected &= kinds[self.triggers] == event_type
        if query.strip():
            term = query.strip().upper()
            matching_companies = np.char.find(self.dataset.panel.company, term) >= 0
            selected &= matching_companies[self.companies]
        return np.flatnonzero(selected)

    def page(self, *, offset, limit, **filters):
        matching = self.select(**filters)
        return {
            'items': [self.event(self.companies[i], self.triggers[i]) for i in matching[offset:offset + limit]],
            'total': len(matching),
        }


def combined_card(row):
    """Use neutral display labels while preserving the original provenance and company ID."""
    if not row.get('synthetic_company_id'):
        return row
    row['source']['name'] = 'Архив наблюдений'
    row['description'] = f'{row["title"]}. Запись из архива наблюдений по компании {row["subject"]}.'
    row['display_facts'][0]['label'] = 'Дата среза'
    row['display_facts'][1]['label'] = 'Дата наблюдения'
    row['display_facts'] = row['display_facts'][:2]
    if row['review_reasons']:
        row['review_reasons'] = ['Наблюдение требует проверки.']
    if row['action'] and not row['action']['products']:
        row['action']['why'] = 'В архиве сохранено наблюдение по этому триггеру.'
        next_step = row['action']['rule']['product'] + ' и сверить исходное наблюдение.'
        row['action']['next'] = row['action']['rule']['checks'] = next_step
    return row


def combined_page(feed, entries, *, lane, event_type, signals, since, until, query, offset, limit):
    import numpy as np

    filters = dict(lane=lane, event_type=event_type, signals=signals, since=since, until=until, query=query)
    matches = feed.select(**filters) if feed else np.array([], dtype=int)
    start = day_bound(since) if since else 0
    stop = day_bound(until) if until else float('inf')
    term = query.strip().casefold()
    real = []
    for row in entries:
        day = day_bound(row['source']['published_at'] or row['observed_at'])
        if start <= day < stop and (term in row['subject'].casefold() or term in (row['inn'] or '')):
            real.append((day, row))
    real.sort(key=lambda item: item[0], reverse=True)
    total = len(matches) + len(real)
    # Reserve the real rows' positions in the combined order. Only render the requested page.
    positions = [
        int(index) + i for i, index in enumerate(
            np.searchsorted(-feed.days[matches] if feed else [], [-day for day, _ in real], side='right')
        )
    ]
    items = []
    for position in range(offset, min(offset + limit, total)):
        real_index = bisect_left(positions, position)
        if real_index < len(positions) and positions[real_index] == position:
            items.append(real[real_index][1])
        elif feed:
            i = matches[position - real_index]
            items.append(combined_card(feed.event(feed.companies[i], feed.triggers[i])))
    return {'items': items, 'total': total}


def day_bound(value):
    try:
        if len(value) == 10:
            return date.fromisoformat(value).toordinal()
        timestamp = datetime.fromisoformat(value)
        return (timestamp.astimezone(MSK) if timestamp.tzinfo else timestamp).date().toordinal()
    except ValueError as exc:
        raise HTTPException(422, 'Некорректная дата периода') from exc


@lru_cache(maxsize=1)
def synthetic_feed(directory: str):
    dataset = get_dataset(directory)
    import numpy as np
    from psb_signals.catalog import read_catalog

    panel = dataset.panel
    try:
        catalog = read_catalog(Path(directory) / 'data' / 'trigger_catalog.csv')
        if tuple(trigger.id for trigger in catalog) != dataset.trigger_ids:
            raise ValueError('The event catalog does not match the dataset')
    except (OSError, KeyError, ValueError) as exc:
        raise HTTPException(503, 'Каталог синтетических событий недоступен') from exc
    rows, columns = np.nonzero((panel.age >= 0) & (panel.age <= 90))
    days = panel.cutoff[rows] - panel.age[rows, columns]
    order = np.argsort(-days, kind='stable')
    rows, columns, days = rows[order], columns[order], days[order]
    confirmed = (panel.quality[rows, columns] >= .8) & (panel.origin[rows, columns] > 0)
    directions = np.array([trigger.route in ('risk', 'opportunity') for trigger in catalog])
    return SyntheticFeed(dataset, catalog, rows, columns, days, confirmed, confirmed & directions[columns],
                         date.fromordinal(int(panel.cutoff.max())))
