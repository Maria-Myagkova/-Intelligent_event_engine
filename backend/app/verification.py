import re
from decimal import Decimal
from .schemas import Candidate


def valid_inn(value: str) -> bool:
    if not re.fullmatch(r'(?:[0-9]{10}|[0-9]{12})', value) or len(set(value)) == 1:
        return False
    digits = list(map(int, value))
    def check(weights):
        return sum(d * w for d, w in zip(digits, weights)) % 11 % 10
    if len(value) == 10:
        return check([2, 4, 10, 3, 5, 9, 4, 6, 8]) == digits[9]
    return (check([7, 2, 4, 10, 3, 5, 9, 4, 6, 8]) == digits[10]
            and check([3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8]) == digits[11])


def numbers(quote: str) -> set[Decimal]:
    found = set()
    for match in re.finditer(r'(?<!\d)\d+(?: \d{3})*(?:[.,]\d+)?', quote):
        value = Decimal(match.group().replace(' ', '').replace(',', '.'))
        tail = quote[match.end():].lstrip().lower()
        multiplier = 1000000000 if tail.startswith('млрд') else 1000000 if tail.startswith('млн') else 1000 if tail.startswith('тыс') else 1
        found.add(value * multiplier)
    return found


def verify(candidate: Candidate, text: str, offset: int = 0):
    evidence, errors = [], []
    def anchor(field, quote):
        at = text.find(quote)
        if at < 0:
            errors.append(f'{field}: цитата не найдена в тексте')
        else:
            evidence.append({'field': field, 'quote': quote, 'start': offset + at, 'end': offset + at + len(quote)})
    anchor('event_type', candidate.event_quote)
    if candidate.event_type == 'hiring_growth':
        quote = candidate.event_quote.casefold()
        comparison = re.search(r'рост|увелич|вырос|возрос|нараст|наращ|расшир\w*\s+штат', quote)
        subject = re.search(r'ваканси|найм|набор|штат|персонал|сотрудник', quote)
        if not comparison or not subject:
            errors.append('hiring_growth: цитата не подтверждает рост относительно другого состояния; одиночная вакансия не рост найма')
    for field in ['subject', 'inn', 'stage', 'event_date', 'source_as_of', 'contract_number', 'amount', 'currency', 'advance_percent', 'payment_days']:
        fact = getattr(candidate, field)
        if fact is None:
            continue
        anchor(field, fact.quote)
        if field in ['subject', 'inn', 'stage', 'contract_number'] and str(fact.value) not in fact.quote:
            errors.append(f'{field}: значение не подтверждено цитатой')
        elif field in ['amount', 'advance_percent', 'payment_days'] and fact.value not in numbers(fact.quote):
            errors.append(f'{field}: число не подтверждено цитатой')
        elif field in ['event_date', 'source_as_of']:
            d = fact.value
            months = ['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря']
            variants = [d.isoformat(), d.strftime('%d.%m.%Y'), f'{d.day} {months[d.month-1]} {d.year}', f'{d.day:02d} {months[d.month-1]} {d.year}']
            if not any(v in fact.quote.lower() for v in variants):
                errors.append(f'{field}: дата не подтверждена цитатой')
        elif field == 'currency':
            aliases = {'RUB': ['руб', '₽', 'RUB'], 'USD': ['USD', 'доллар', '$'], 'EUR': ['EUR', 'евро', '€']}
            if not any(s.lower() in fact.quote.lower() for s in aliases.get(fact.value, [fact.value])):
                errors.append('currency: валюта не подтверждена цитатой')
    if candidate.inn and not valid_inn(candidate.inn.value):
        errors.append('inn: неверная контрольная сумма ИНН')
    if candidate.advance_percent and candidate.advance_percent.value > 100:
        errors.append('advance_percent: процент больше 100')
    if candidate.payment_days and candidate.payment_days.value % 1:
        errors.append('payment_days: ожидается целое число дней')
    if candidate.amount is not None and candidate.currency is None:
        errors.append('amount: неизвестна валюта суммы')
    return evidence, errors
