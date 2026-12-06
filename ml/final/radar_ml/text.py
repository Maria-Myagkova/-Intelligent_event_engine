"""Grouped validation of text and card classification."""
import re
from collections import Counter
from urllib.parse import urlsplit

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import GroupKFold
from sklearn.multiclass import OneVsRestClassifier
from sklearn.naive_bayes import ComplementNB
from sklearn.pipeline import FeatureUnion, make_pipeline
from sklearn.svm import LinearSVC

from .news_rules import NEWS_EXAMPLES, news_kind

SEED = 2026
TAX = {'tax_debt','tax_debt_change','tax_debt_appeared','tax_debt_decreased'}
FINANCIAL = {'financial_snapshot','headcount_snapshot'}
DEALS = {'contract_signed','procurement_notice','support_program','support_observed','grant_support'}
PROJECTS = {'deployment','pilot_completed','investment_plan','product_registry','expansion'}
FAMILY = {
    label: family
    for family, labels in [('фнс', TAX), ('отчётность', FINANCIAL),
                           ('закупки_поддержка', DEALS), ('проекты', PROJECTS)]
    for label in labels
}
FAMILIES = sorted(set(FAMILY.values()))
STRIP_ID = re.compile(r'\b\d{7,}\b')
LINEAR_WIN = 'TF-IDF символы и слова + LinearSVC'


def normalize(text):
    return STRIP_ID.sub(' номер ', re.sub(r'\s+', ' ', str(text).replace('ё','е'))).strip()


def url_group(s):
    url = urlsplit(s)
    return url.netloc.removeprefix('www.') + url.path.rstrip('/') + '?' + url.query


def char():
    return TfidfVectorizer(analyzer='char', ngram_range=(3,5), sublinear_tf=True, min_df=1)


def both():
    return FeatureUnion([('char', char()), ('word', TfidfVectorizer(ngram_range=(1,2), sublinear_tf=True))])


def logistic():
    return LogisticRegression(C=5, max_iter=1500, random_state=SEED)


def market_estimators():
    return {
        'TF-IDF символы + логрег': make_pipeline(char(), logistic()),
        'TF-IDF символы и слова + логрег': make_pipeline(both(), logistic()),
        'TF-IDF символы + LinearSVC': make_pipeline(char(), LinearSVC(C=1.2, random_state=SEED)),
        LINEAR_WIN: make_pipeline(both(), LinearSVC(C=1.2, random_state=SEED)),
        'TF-IDF символы + ComplementNB': make_pipeline(char(), ComplementNB(alpha=.35)),
    }


def support(frame):
    return frame.groupby('label').agg(rows=('group','size'), groups=('group','nunique')).reset_index()


def classification_metrics(frame, pred, covered, supported):
    actual = frame.label
    w = (1 / frame.groupby(['group','label']).label.transform('size')).to_numpy()
    pos = actual.eq('contract_signed').to_numpy()
    forecast = np.asarray(pred) == 'contract_signed'
    notice_or_result = actual.isin(['procurement_notice','procurement_result']).to_numpy()
    idx = actual.isin(supported)
    return {
        'n': len(actual), 'groups': frame.group.nunique(), 'typ_count': actual.nunique(),
        'evaluated_rows_when_label_seen': int(covered.sum()), 'accuracy': accuracy_score(actual, pred, sample_weight=w),
        'macro_f1_all': f1_score(actual, pred, labels=sorted(set(actual)), average='macro', zero_division=0, sample_weight=w),
        'macro_f1_with_repeated_groups': f1_score(
            actual[idx], np.asarray(pred)[idx], labels=supported, average='macro', zero_division=0, sample_weight=w[idx],
        ),
        'repeated_class_count': len(supported),
        'contract_found': int((forecast & pos).sum()), 'contract_predicted': int(forecast.sum()),
        'contract_total': int(pos.sum()), 'contract_on_notice_or_result': int((forecast & notice_or_result).sum()),
        'contract_precision': float((forecast & pos).sum() / forecast.sum()) if forecast.sum() else None,
        'contract_recall': float((forecast & pos).sum() / pos.sum()) if pos.sum() else None,
    }


def splits(frame):
    folds = GroupKFold(n_splits=5, shuffle=True, random_state=SEED)
    for i, (fit, test) in enumerate(folds.split(frame, groups=frame.group), 1):
        train, hold = frame.iloc[fit], frame.iloc[test]
        assert set(train.group).isdisjoint(hold.group)
        assert set(train.source_url).isdisjoint(hold.source_url)
        yield i, fit, test, train, hold


def vote(predictions, order):
    # The first member resolves ties, matching the prior benchmark.
    result = []
    for row in zip(*(predictions[key] for key in order)):
        counts = Counter(row)
        top = max(counts.values())
        result.append(next(label for label in row if counts[label] == top))
    return np.asarray(result)


def market_experiment(examples, reviewed):
    frame = examples.rename(columns={'case_id':'group'}).copy()
    frame['raw_text'] = frame.text
    frame['text'] = frame.text.map(normalize)
    counts = support(frame)
    supported = sorted(counts.loc[counts.groups.ge(2), 'label'])
    folds = list(splits(frame))
    predictions = {}
    seen = np.zeros(len(frame), bool)
    fold_ids = np.zeros(len(frame), dtype=int)
    for name in market_estimators():
        pred = np.empty(len(frame), dtype=object)
        for i, fit, test, train, hold in folds:
            est = market_estimators()[name]
            est.fit(train.text, train.label)
            pred[test] = est.predict(hold.text)
            seen[test] = hold.label.isin(train.label)
            fold_ids[test] = i
        predictions[name] = pred
    three = [LINEAR_WIN, 'TF-IDF символы + логрег', 'TF-IDF символы + ComplementNB']
    five = [LINEAR_WIN] + [n for n in predictions if n != LINEAR_WIN]
    predictions['Голосование трёх'] = vote(predictions, three)
    predictions['Голосование пяти'] = vote(predictions, five)
    scores = pd.DataFrame([
        dict(model=name, **classification_metrics(frame, pred, seen, supported))
        for name, pred in predictions.items()
    ]).sort_values('macro_f1_all', ascending=False, ignore_index=True)
    winner = scores.loc[~scores.model.str.startswith('Голосование')].iloc[0].model
    oof = frame[['group','source_url','label','stage','raw_text']].assign(
        prediction=predictions[winner], fold=fold_ids, label_seen_in_fold=seen,
    )

    raw = reviewed.copy()
    raw['text'] = [normalize(f'{a}. {b}') for a,b in zip(raw.title, raw.source_excerpt)]
    assert set(raw.source_url.map(url_group)).isdisjoint(frame.source_url.map(url_group))
    base = [(text,'no_target_event' if label=='other' else label)
            for label, texts in NEWS_EXAMPLES.items() for text in texts]
    baseline_x = [normalize(text) for text, _ in base]
    baseline_y = [label for _, label in base]
    raw['Действующие правила + ML'] = [
        'no_target_event' if (label := news_kind(a,b)) == 'other' else label
        for a,b in zip(raw.title, raw.source_excerpt)
    ]
    baseline = market_estimators()['TF-IDF символы + логрег'].fit(baseline_x, baseline_y)
    raw['Базовая логрег'] = baseline.predict(raw.text)
    training_x = baseline_x + frame.text.tolist()
    training_y = baseline_y + frame.label.tolist()
    external = {name: est.fit(training_x, training_y).predict(raw.text) for name, est in market_estimators().items()}
    raw['Логрег + рыночные тексты'] = external['TF-IDF символы + логрег']
    raw['Лидер по рыночным текстам'] = external[winner]
    raw['Голосование трёх'] = vote(external, three)
    raw['Голосование пяти'] = vote(external, five)
    columns = ['label','title','source_url','Действующие правила + ML','Базовая логрег','Логрег + рыночные тексты',
               'Лидер по рыночным текстам','Голосование трёх','Голосование пяти']
    return scores, counts, oof, raw[columns]


def capture_card(e):
    label = e['kind']
    supplied = [q.get('quote','')[:300] for q in e['evidence']]
    if label in TAX:
        return normalize(' '.join(supplied[:1]) or 'ФНС запись по организации')
    if label in FINANCIAL:
        return normalize(' '.join(supplied) + ' ' + ' '.join(e['facts']))
    if label in ('grant_support','support_observed'):
        return normalize(str(e['facts'].get('Вид поддержки','')) + ' ' + str(e['facts'].get('Организация','')))
    if label == 'contract_signed':
        return normalize(' '.join(supplied) + ' ' + str(e['facts'].get('Предмет','')))
    return normalize(e['title'] + '. ' + ' '.join(supplied))


def group_card(e):
    if e['kind'] in TAX:
        return 'обе-выгрузки-задолженности-фнс'
    if 'запустили' in e['title'].casefold() and 'серпухов' in e['title'].casefold():
        return 'серпухов-складской-комплекс'
    return e.get('episode') or url_group(e['url'])


def source_family(value):
    if value == 'ФНС · Задолженность':
        return 'фнс'
    if value in ('ФНС · Численность','ФНС · Доходы и расходы'):
        return 'отчётность'
    if value == 'ФНС · Получатели поддержки' or 'ЕИС' in value or 'Меры поддержки' in value:
        return 'закупки_поддержка'
    return 'проекты'


def fit_probabilities(x, y, x_test, labels, ovr=False):
    found = sorted(set(y))
    out = np.zeros((x_test.shape[0], len(labels)))
    if not found:
        return out
    if len(found) == 1:
        out[:, labels.index(found[0])] = 1
        return out
    clf = (OneVsRestClassifier(logistic()) if ovr else logistic()).fit(x, y)
    out[:, [labels.index(c) for c in clf.classes_]] = clf.predict_proba(x_test)
    return out


def catalogue_experiment(events):
    frame = pd.DataFrame([
        dict(group=group_card(e), label=e['kind'], text=capture_card(e),
             source=e['source'], source_url=e['url'], title=e['title'])
        for e in events
    ])
    frame['family'] = frame.label.map(FAMILY)
    frame['route'] = frame.source.map(source_family)
    labels = sorted(FAMILY)
    assert set(labels) == set(frame.label)
    frame['input'] = frame.source + '. ' + frame.text
    counts = support(frame)
    supported = sorted(counts.loc[counts.groups.ge(2), 'label'])
    names = ['1 общая (multinomial)', '16 отдельных (OvR)', '4 эксперта + правила маршрута',
             '5 моделей (роутер + 4 эксперта)']
    preds = {name: np.empty(len(frame), dtype=object) for name in names}
    seen = np.zeros(len(frame), bool)
    for _, fit, test, train, hold in splits(frame):
        seen[test] = hold.label.isin(train.label)
        vectorizer = char()
        xt = vectorizer.fit_transform(train.input)
        xv = vectorizer.transform(hold.input)
        for index, ovr in enumerate((False,True)):
            probability = fit_probabilities(xt, train.label, xv, labels, ovr)
            preds[names[index]][test] = np.asarray(labels)[probability.argmax(axis=1)]
        group_prob = fit_probabilities(xt, train.family, xv, FAMILIES)
        source_prob = np.stack([hold.route.eq(f).to_numpy() for f in FAMILIES], axis=-1).astype(float)
        distributions = [np.zeros((len(hold),len(labels))), np.zeros((len(hold),len(labels)))]
        for col, family in enumerate(FAMILIES):
            mask = train.family.eq(family).to_numpy()
            member_labels = sorted(k for k in FAMILY if FAMILY[k] == family)
            if not mask.any():
                continue
            expert = fit_probabilities(xt[mask], train.label.iloc[np.flatnonzero(mask)], xv, member_labels)
            for dst, router in zip(distributions, (source_prob, group_prob)):
                dst[:, [labels.index(x) for x in member_labels]] = expert * router[:, col, None]
        for index, dist in enumerate(distributions, 2):
            prediction = np.asarray(labels, dtype=object)[dist.argmax(axis=1)]
            prediction[dist.sum(axis=1) == 0] = 'abstain'
            preds[names[index]][test] = prediction
    rows = [
        dict(model=name, **classification_metrics(frame, pred, seen, supported),
             abstain_count=int(np.sum(pred == 'abstain'))) for name, pred in preds.items()
    ]
    return pd.DataFrame(rows), counts
