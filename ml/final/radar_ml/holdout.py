"""Frozen publication test, with training stages compared on the same cases."""
from collections import Counter

import numpy as np
import pandas as pd
from sklearn.metrics import precision_recall_fscore_support

from .text import LINEAR_WIN, market_estimators, news_kind, NEWS_EXAMPLES, normalize, url_group, vote

LOGISTIC = 'TF-IDF символы + логрег'
SVC = LINEAR_WIN
VOTERS = [SVC, LOGISTIC, 'TF-IDF символы + ComplementNB']
CONFIRMED = {'deployment', 'expansion', 'pilot_completed', 'support_awarded', 'product_registry', 'contract_signed'}


def summarize(actual, predicted, labels):
    p, r, f, support = precision_recall_fscore_support(actual, predicted, labels=labels, zero_division=0)
    detail = pd.DataFrame({'label':labels, 'published':support, 'precision':p, 'recall':r, 'f1':f})
    detail['predicted'] = [int((predicted == label).sum()) for label in labels]
    detail['correct'] = [int(((actual == label) & (predicted == label)).sum()) for label in labels]
    mistaken = np.isin(actual, ['investment_plan', 'no_target_event', 'support_program']) & np.isin(predicted, sorted(CONFIRMED))
    correct = int((actual == predicted).sum())
    return {
        'publications':len(actual), 'correct':correct, 'accuracy':correct / len(actual),
        'macro_f1':float(f.mean()), 'false_confirmations':int(mistaken.sum()),
        'unconfirmed_or_context':int(np.isin(actual, ['investment_plan','no_target_event','support_program']).sum()),
    }, detail


def new_publication_benchmark(publications, market, additions, seven):
    source_links = set(publications.source_url.map(url_group))
    origin_groups = set(publications.case_id)
    assert publications.case_id.is_unique and len(source_links) == len(publications)
    assert source_links.isdisjoint(pd.concat([market.source_url, additions.source_url, seven.source_url]).map(url_group))
    assert origin_groups.isdisjoint(pd.concat([market.case_id, additions.case_id]))
    assert additions.case_id.nunique() * 3 == len(additions)

    records = publications.copy()
    x = (records.title + '. ' + records.source_excerpt).map(normalize)
    actual = records.label.to_numpy()
    labels = sorted(set(actual))
    base = [(normalize(text), 'no_target_event' if label == 'other' else label)
            for label, texts in NEWS_EXAMPLES.items() for text in texts]
    base_x, base_y = map(list, zip(*base))
    prior_x = base_x + market.text.map(normalize).tolist()
    prior_y = base_y + market.label.tolist()
    now_x = prior_x + additions.text.map(normalize).tolist()
    now_y = prior_y + additions.label.tolist()

    active = np.array(['no_target_event' if (label := news_kind(title, excerpt)) == 'other' else label
                       for title, excerpt in zip(records.title, records.source_excerpt)])
    majority = Counter(actual).most_common(1)[0][0]
    predictions = {'Правила сервиса + ML':active, 'Самый частый тип (ориентир)':np.full(len(x), majority)}
    for key, train_x, train_y in [('базовые примеры',base_x,base_y), ('+102 текста',prior_x,prior_y),
                                  ('+102 и +36 текстов',now_x,now_y)]:
        models = market_estimators()
        measured = {name:models[name].fit(train_x, train_y).predict(x) for name in VOTERS}
        predictions[f'Логрег · {key}'] = measured[LOGISTIC]
        if key != 'базовые примеры':
            predictions[f'LinearSVC · {key}'] = measured[SVC]
            predictions[f'Голосование · {key}'] = vote(measured, VOTERS)

    summary, by_label = [], []
    for name,pred in predictions.items():
        totals, detail = summarize(actual, pred, labels)
        summary.append(dict(model=name, **totals))
        by_label.append(detail.assign(model=name))
        records[name] = pred
    return pd.DataFrame(summary), pd.concat(by_label,ignore_index=True), records


def summarize_dependence(snapshot):
    edges = pd.DataFrame(snapshot['relationships'])
    assert len(edges) == 12
    assert snapshot['control_tests']['same_project_in_order']
    assert not any(v for k,v in snapshot['control_tests'].items() if k != 'same_project_in_order')
    assert (edges.verified_pairs <= edges.cooccurring_companies).all()
    assert set(snapshot['observed_trigger_types']) == set(snapshot['matching_events_by_trigger'])
    source_data = pd.DataFrame([
        {'catalogue_triggers':snapshot['catalog_size'], 'connected_to_real_source':len(snapshot['mapped_triggers']),
         'observed_trigger_types':len(snapshot['observed_trigger_types']), 'companies':snapshot['pilot_companies'],
         'companies_with_evidence':snapshot['pilot_with_mapped_observation'],
         'source_confirmed_pairs':int(edges.verified_pairs.sum()), 'snapshot_msk':snapshot['as_of_msk']},
    ])
    edges['first'] = edges['first'].map(', '.join)
    edges['second'] = edges['second'].map(', '.join)
    return source_data, edges
