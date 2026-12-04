"""Explicit metrics for manually labelled extraction cases, independent of the LLM."""
from collections import defaultdict
import re
from .schemas import Extraction

FIELDS = ['subject_role', 'inn', 'stage', 'event_date', 'source_as_of', 'contract_number',
          'amount', 'currency', 'advance_percent', 'payment_days']


def subject_key(name):
    return ' '.join(re.findall(r'\w+', name.casefold().replace('ё', 'е')))


def event_key(candidate, aliases):
    name = subject_key(candidate.subject.value)
    return candidate.event_type, aliases.get(name, name), candidate.modality


def value(candidate, field):
    item = getattr(candidate, field)
    return item.value if hasattr(item, 'value') else item


def score(gold: Extraction, predicted: Extraction, subject_aliases=None):
    aliases = {subject_key(alias): subject_key(name) for alias, name in (subject_aliases or {}).items()}
    groups = defaultdict(list)
    for candidate in predicted.events:
        groups[event_key(candidate, aliases)].append(candidate)
    tp = 0
    fields = {name: {'correct': 0, 'total': 0} for name in FIELDS}
    for expected in gold.events:
        group = groups[event_key(expected, aliases)]
        if not group:
            continue
        actual = group.pop(0)
        tp += 1
        for name in FIELDS:
            fields[name]['total'] += 1
            fields[name]['correct'] += int(value(expected, name) == value(actual, name))
    return {'tp': tp, 'fp': len(predicted.events) - tp, 'fn': len(gold.events) - tp, 'fields': fields}
