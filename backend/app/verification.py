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


NUMBER = re.compile(r'(?<![\d−-])\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?(?!\d)')
SCALE = re.compile(r'^\s*(млрд|млн|тыс)(?:\.|\b)', re.IGNORECASE)
CURRENCY = {
    'RUB': r'₽|(?<!\w)руб(?:\.|л\w*|\b)|\bRUB\b',
    'USD': r'\$|\b(?:USD|доллар\w*)\b',
    'EUR': r'€|\b(?:EUR|евро)\b',
    'CNY': r'¥|\b(?:CNY|RMB|юан[ьяей]\w*)\b',
    'KZT': r'₸|\b(?:KZT|тенге)\b',
    'BYN': r'\bBYN\b|\bбелорусск\w*\s+руб\w*',
    'GBP': r'£|\bGBP\b|\bфунт\w*\s+стерлинг\w*',
    'TRY': r'₺|\bTRY\b|\bтурецк\w*\s+лир\w*',
    'INR': r'₹|\bINR\b|\bиндийск\w*\s+рупи\w*',
    'AED': r'\bAED\b|\bдирхам\w*',
}
GENERIC_SUBJECT = re.compile(
    r'(?:компани[яиею]|предприяти[еяюи]|организаци[яиюе]|курорт(?:а|е|у|ом)?|'
    r'завод(?:а|е|у|ом)?|работодател[ьяюе]|поставщик[ауе]?|заказчик[ауе]?|'
    r'участник[аиуе]?|программ[аеуы]|она|оно|он|они|мсп)',
    re.IGNORECASE,
)


def numeric_mentions(quote: str):
    for match in NUMBER.finditer(quote):
        amount = Decimal(re.sub(r'\s', '', match.group()).replace(',', '.'))
        tail = quote[match.end():]
        scale = SCALE.match(tail)
        if scale:
            amount *= {'млрд': 10**9, 'млн': 10**6, 'тыс': 10**3}[scale[1].lower()]
            tail = tail[scale.end():]
        yield amount, tail, quote[:match.start()]


def numbers(quote: str) -> set[Decimal]:
    return {number for number, _, _ in numeric_mentions(quote)}


def currency_pattern(code):
    if code in CURRENCY:
        return CURRENCY[code]
    return r'\b' + re.escape(code) + r'\b' if re.fullmatch(r'[A-Z]{3}', code) else r'(?!)'


def numeric_fact_supported(field, fact, currency):
    for number, tail, before in numeric_mentions(fact.quote):
        if number != fact.value:
            continue
        if field == 'advance_percent' and re.match(r'\s*(?:%|процент\w*\b)', tail, re.I):
            return True
        if field == 'payment_days' and re.match(r'\s*(?:(?:рабоч|календарн|банковск)\w*\s+)?(?:дн\w*|суток)\b', tail, re.I):
            return True
        if field == 'amount' and currency:
            if re.search(r'\b(?:до|от|свыше|более|менее|около|примерно|порядка|минимум|максимум)\s*$', before, re.I):
                continue
            pattern = currency_pattern(currency.value)
            if (re.match(r'\s*(?:' + pattern + ')', tail, re.I)
                    or re.search(r'(?:' + pattern + r')\s*$', before, re.I)):
                return True
    return False


def verify(candidate: Candidate, text: str, offset: int = 0):
    evidence, errors = [], []
    event_at = text.find(candidate.event_quote)

    def anchor(field, quote):
        matches = list(re.finditer(re.escape(quote), text))
        if not matches:
            errors.append(f'{field}: цитата не найдена в тексте')
        else:
            at = min(matches, key=lambda m: abs(m.start() - event_at)).start()
            evidence.append({'field': field, 'quote': quote, 'start': offset + at, 'end': offset + at + len(quote)})
            return at
        return None

    anchor('event_type', candidate.event_quote)
    if candidate.event_type == 'funding_raised' and candidate.modality == 'fact':
        if not re.search(r'привл[её][кч]|получи|выдел[еи]|предостав|одобр|откры[лт]\w*\s+кредит',
                         candidate.event_quote, re.I):
            errors.append('event_type: цитата не подтверждает получение или одобрение финансирования')
    if GENERIC_SUBJECT.fullmatch(candidate.subject.value.strip(' «»"')):
        errors.append('subject: нужно конкретное название субъекта из текста')
    if candidate.event_type == 'contract_signed' and candidate.modality == 'fact':
        left = text[max(0, event_at - 40):event_at] if event_at > 0 else ''
        negation = r'\b(?:не\s+(?:был[оиа]?\s+)?|отказ\w*\s+(?:от\s+)?)'
        prefix = re.search(negation + '$', left.casefold())
        clause = (prefix[0] if prefix else '') + candidate.event_quote.casefold()
        if re.search(negation + r'(?:подпис\w*|заключ\w*)', clause):
            errors.append('event_type: цитата отрицает подписание или заключение договора')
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
        place = anchor(field, fact.quote)
        if field in ['subject', 'stage', 'contract_number'] and str(fact.value) not in fact.quote:
            errors.append(f'{field}: значение не подтверждено цитатой')
        elif field == 'inn' and not re.search(r'(?<!\d)' + re.escape(fact.value) + r'(?!\d)', fact.quote):
            errors.append('inn: значение целиком не найдено в цитате')
        elif field in ['amount', 'advance_percent', 'payment_days']:
            if not numeric_fact_supported(field, fact, candidate.currency):
                errors.append(f'{field}: число и его единица не подтверждены одной цитатой')
            elif field == 'amount' and place is not None and re.match(r'\s*\d', fact.quote):
                before = text[max(0, place - 30):place]
                if re.search(r'\b(?:до|от|свыше|более|менее|около|примерно|порядка|минимум|максимум)\s*$', before, re.I):
                    errors.append('amount: цитата опустила границу или признак приблизительной суммы')
        elif field in ['event_date', 'source_as_of']:
            d = fact.value
            months = ['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря']
            month = months[d.month - 1]
            pattern = rf'(?<!\d)(?:{d.isoformat()}|0?{d.day}\.0?{d.month}\.{d.year}|0?{d.day}\s+{month}\s+{d.year})(?!\d)'
            if not re.search(pattern, fact.quote.lower()):
                errors.append(f'{field}: дата не подтверждена цитатой')
        elif field == 'currency':
            if not re.search(currency_pattern(fact.value), fact.quote, re.I):
                errors.append('currency: валюта не подтверждена цитатой')
    for detail in candidate.details:
        anchor(detail.kind, detail.quote)
        if detail.value not in detail.quote:
            errors.append(f'{detail.kind}: значение не подтверждено цитатой')
    if candidate.inn:
        explicit_inns = set(re.findall(r'(?i)\bИНН["»]?\s*[:=]?\s*["«]?\s*(\d{12}|\d{10})(?!\d)', text))
        if not valid_inn(candidate.inn.value):
            errors.append('inn: неверная контрольная сумма ИНН')
        if len(explicit_inns) > 1 and (candidate.subject.value not in candidate.inn.quote
                or any(inn != candidate.inn.value and inn in candidate.inn.quote for inn in explicit_inns)):
            errors.append('inn: при нескольких ИНН нужна однозначная цитата с названием и ИНН субъекта')
        if candidate.subject_role in {'program', 'industry'}:
            errors.append('inn: отрасль и программа поддержки не имеют ИНН компании')
    if candidate.advance_percent and candidate.advance_percent.value > 100:
        errors.append('advance_percent: процент больше 100')
    if candidate.payment_days and candidate.payment_days.value % 1:
        errors.append('payment_days: ожидается целое число дней')
    if candidate.amount is not None and candidate.currency is None:
        errors.append('amount: неизвестна валюта суммы')
    return evidence, errors
