"""Evidence wording and abstention for proposed event stages in public text."""
import re

import numpy as np
import pandas as pd

from .holdout import CONFIRMED, LOGISTIC, summarize
from .text import NEWS_EXAMPLES, market_estimators, normalize, url_group

REVIEW = 'review_required'
NONCONFIRMED = {'no_target_event', 'investment_plan', 'support_program', 'procurement_notice', 'procurement_result'}

# Stage-specific claims need an explicit completed action. Future or conditional
# wording can propose a candidate, but it does not corroborate a completed stage.
EVIDENCE = {name: re.compile(source) for name, source in {
    'product_registry': r'(?:вошл[аио]|внес[её]н[аыо]?|включ[её]н[аыо]?|включили|пополнил[с][яь]).{0,85}(?:реестр|перечень)|реестр.{0,85}пополнил',
    'support_awarded': r'(?:выиграл[аи]?|победил[аи]?|стал[аи]? победител|одобрили|одобрено).{0,100}(?:грант|субсиди|займ|отбор)|(?:субсиди|грант|займ).{0,65}(?:одобрен|выделен|предоставлен)|(?:получил[аи]?|выделил[аи]?|предоставил[аи]?).{0,100}(?:грант|субсиди|льготн.{0,25}за[еёий]м)|(?:получит|получат).{0,55}(?:грант|субсиди).{0,150}(?:выиграл|победител|одобрил)',
    'pilot_completed': r'(?:успешно (?:прош[её]л|испытал|испытан|протестирова)|в полном объ[её]ме заверш|заверш[её]н[аыо]?|завершил[аи]?).{0,70}(?:пилот|испытан|тестир)|(?:пилот|испытан|тестир).{0,75}(?:успешно заверш|заверш[её]н|успешно пройден)|(?:успешно )?(?:испыта[лн][аыи]?|протестирован[аыо]?).{0,50}(?:робот|платформ|комплекс)|без передачи управления',
    'expansion': r'(?:открыл[аи]?|запустил[аи]?|вв[её]л[аи]?|введ[её]н[аыо]?|запущ[её]н[аыо]?|открыт[аыо]?).{0,48}(?:завод|фабрик|нов.{0,18}цех|серийн.{0,20}производств|нов.{0,30}лини)|(?:масштабировал[аи]?|тиражировал[аи]?|расширил[аи]?).{0,95}(?:площадк|предприяти|мощност)',
    'deployment': r'введ[её]н[аыо]?.{0,35}в эксплуатаци|внедрил[аи]?|внедр[её]н[аыо]?|запустил[аи]?.{0,68}(?:комплекс|линию|робот|оборудован)|(?:робот|оборудован|комплекс).{0,65}(?:заработал|начал[аи]? работ|введ[её]н|смонтирован)|установил[аи]?.{0,45}(?:робот|автоматизированн)|автоматизировал[аи]?.{0,40}производство',
    'contract_signed': r'подписан[аыо]?[\s\-].{0,25}(?:контракт|договор)|(?:заключ[её]н[аыо]?|подписал[аи]?).{0,35}(?:контракт|договор)\b',
}.items()}

PROGRAM = re.compile(r'(?:стартовал|объявлен|объявил|открыт|начал|запускает).{0,70}(?:отбор|при[её]м заявок|конкурс).{0,95}(?:субсид|компенсац|грант|финансирован)|(?:утвердил[аи]? условия|увеличил[аи]? максимальн).{0,75}(?:субсид|за[еёий]м)')
FUTURE = re.compile(r'планир|намерен|будет запущ|запуст[яи]т|появится|начнут|предстоит|начал испытан|стартовал[аи]? испытан|тестируют|будут тестир|проходит испытан')
AWARD_OR_DEMO = re.compile(r'выставк|конференц|преми|стратегическ.{0,25}соглашен|форум|мастер-класс|демоцентр')
PROCUREMENT = re.compile(r'размещение\s*[: .]*\d\d\.\d\d\.20\d\d|опубликовано\s*[: .]*\d\d\.\d\d\.20\d\d|извещение о (?:проведении|закупке)|право заключения договора')


def route(predicted, title, lead):
    title = normalize(title).lower()
    document = f'{title}. {normalize(lead).lower()}'
    if PROCUREMENT.search(document) and not EVIDENCE['contract_signed'].search(title):
        return 'procurement_notice'
    if PROGRAM.search(title) or (PROGRAM.search(document) and not EVIDENCE['support_awarded'].search(title)):
        return 'support_program'
    if EVIDENCE['product_registry'].search(title):
        return 'product_registry'
    if EVIDENCE['support_awarded'].search(title) and not AWARD_OR_DEMO.search(title):
        return 'support_awarded'
    if FUTURE.search(title) or AWARD_OR_DEMO.search(title):
        return REVIEW if predicted in CONFIRMED else predicted
    for label in ('pilot_completed','expansion','deployment'):
        if EVIDENCE[label].search(title):
            return label
    if predicted in CONFIRMED and not EVIDENCE[predicted].search(document):
        return REVIEW
    return predicted


def confirmation_guard(predicted, title, lead):
    if predicted not in CONFIRMED:
        return predicted
    title = normalize(title).lower()
    document = f'{title}. {normalize(lead).lower()}'
    if EVIDENCE[predicted].search(document) and not FUTURE.search(title) and not AWARD_OR_DEMO.search(title):
        return predicted
    return REVIEW


def interval(successes, n):
    """Wilson interval for a proportion, because rare categories have few examples."""
    if n == 0:
        return np.nan, np.nan
    z = 1.959963984540054
    p = successes / n
    denominator = 1 + z*z/n
    center = (p + z*z/(2*n)) / denominator
    width = z*np.sqrt(p*(1-p)/n + z*z/(4*n*n)) / denominator
    return max(0.,center-width), min(1.,center+width)


def fit_publication_classifier(market):
    model = market_estimators()[LOGISTIC]
    examples = [(normalize(text), 'no_target_event' if label == 'other' else label)
                for label,texts in NEWS_EXAMPLES.items() for text in texts]
    texts, labels = map(list,zip(*examples))
    return model.fit(texts + market.text.map(normalize).tolist(),labels + market.label.tolist())


def benchmark_stages(first, rare, market, additions, seven):
    src = pd.concat([market.source_url, additions.source_url, seven.source_url, first.source_url])
    assert rare.case_id.is_unique and rare.source_url.map(url_group).is_unique
    assert set(rare.source_url.map(url_group)).isdisjoint(src.map(url_group))
    assert set(rare.case_id).isdisjoint(set(first.case_id).union(market.case_id,additions.case_id))
    model = fit_publication_classifier(market)
    aggregate, by_stage, audits = [], [], []
    for subset, dataset in [('первичный тест',first),('редкие стадии',rare)]:
        text = (dataset.title + '. ' + dataset.source_excerpt).map(normalize)
        truth = dataset.label.to_numpy()
        guessed = model.predict(text)
        reviewed = np.array([route(g,t,e) for g,t,e in zip(guessed,dataset.title,dataset.source_excerpt,strict=True)])
        guarded = np.array([confirmation_guard(g,t,e) for g,t,e in zip(guessed,dataset.title,dataset.source_excerpt,strict=True)])
        assert np.all((guarded == guessed) | (guarded == REVIEW))
        subset_labels = sorted(set(truth))
        audits.append(dataset.assign(test=subset, baseline=guessed, with_stage_checks=reviewed, confirmation_guard=guarded))
        for name,pred in [('Логрег +102',guessed),('Логрег + правила стадии',reviewed),('Логрег + проверка подтверждения',guarded)]:
            stats, per_class = summarize(truth,pred,subset_labels)
            incorrect = np.isin(truth, sorted(NONCONFIRMED)) & np.isin(pred, sorted(CONFIRMED))
            negative_cases = int(np.isin(truth,sorted(NONCONFIRMED)).sum())
            claims = int(np.isin(pred,sorted(CONFIRMED)).sum())
            valid = int(np.sum((truth==pred)&np.isin(truth,sorted(CONFIRMED))))
            aggregate.append({'test':subset,'model':name,'n':stats['publications'],'accuracy':stats['accuracy'],
                              'macro_f1':stats['macro_f1'],'false_confirmation':int(incorrect.sum()),
                              'not_confirmed_count':negative_cases,'manual_review':int(np.sum(pred==REVIEW)),
                              'claim_count':claims,'correct_confirmed_type':valid})
            bounds = [interval(int(r.correct),int(r.published)) for r in per_class.itertuples()]
            per_class[['recall_low','recall_high']] = pd.DataFrame(bounds,index=per_class.index)
            by_stage.append(per_class.assign(test=subset,model=name))
    return pd.DataFrame(aggregate), pd.concat(by_stage,ignore_index=True), pd.concat(audits,ignore_index=True)
