"""Point-in-time FNS ranking with a frozen prospective queue."""
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from .structured import TAX_BALANCES, estimators, fns_tasks, queue, queue_metrics

CATEGORIES = ('cat','sector','region')
PRIOR = 'Простое правило'
CANDIDATE = 'CatBoost'


def categories_from_past(panel):
    fit = panel.loc[panel.split.eq('train')]
    buckets = {}
    for key in CATEGORIES:
        count = fit[key].fillna('missing').value_counts()
        buckets[key] = count[count.ge(20)].index
    return buckets


def paired_queue_interval(actual, model_score, base_score, tie, seed=2026):
    """Paired company bootstrap within the observed calendar transition."""
    actual, tie = np.asarray(actual), np.asarray(tie)
    model_score, base_score = np.asarray(model_score), np.asarray(base_score)
    quota = int(np.ceil(.10 * actual.size))
    draws = np.random.default_rng(seed).integers(0, actual.size, size=(500,actual.size))
    deltas = []
    for selected in draws:
        y, t = actual[selected], tie[selected]
        a, b = model_score[selected], base_score[selected]
        gain = y[np.lexsort((t,-a))[:quota]].mean() - y[np.lexsort((t,-b))[:quota]].mean()
        deltas.append((gain,average_precision_score(y,a)-average_precision_score(y,b)))
    low, high = np.quantile(deltas,[.025,.975],axis=0)
    return {'precision_gain_low':low[0],'precision_gain_high':high[0],
            'ap_gain_low':low[1],'ap_gain_high':high[1],'resamples':len(draws)}


def forward_protocol(past, november, study_metadata, release_check, *, save_snapshot=None):
    """Use only the old training companies and data available at the stated publication dates."""
    assert past.company_id.is_unique and november.company_id.is_unique
    assert set(past.company_id) == set(november.company_id)
    vintage = study_metadata['registry_observed']
    first, second = study_metadata['as_of'], study_metadata['next_publication']
    third = release_check['next_requested_publication']
    assert vintage <= first < second < third
    assert second == release_check['latest_usable_publication']
    indexed = november.set_index('company_id').reindex(past.company_id)
    np.testing.assert_allclose(indexed.debt_rub, past.next_debt_rub, rtol=0, atol=1e-6, equal_nan=True)
    current = past.drop(columns=[*TAX_BALANCES,'next_debt_rub']).merge(november,on='company_id',validate='one_to_one')
    current['next_debt_rub'] = np.nan  # Reserve a column in the encoder. No future labels are used.
    buckets = categories_from_past(past)
    history, coverage = fns_tasks(past,first,second,restrict_to_published_pair=False,category_buckets=buckets)
    forecasts, _ = fns_tasks(current,second,third,restrict_to_published_pair=False,category_buckets=buckets)
    metrics, predictions, intervals = [], [], []
    for (name, old, x, heuristic), (future_name,new,x_new,_) in zip(history,forecasts,strict=True):
        assert name == future_name
        train, test = old[old.split.eq('train')], old[old.split.eq('test')]
        unseen = new[new.split.eq('test')].drop(columns='y')
        assert set(train.index).isdisjoint(test.index) and set(train.index).isdisjoint(unseen.index)
        candidates = estimators()
        fixed = candidates[CANDIDATE].fit(x.loc[train.index],train.y)
        historic_scores = fixed.predict_proba(x.loc[test.index])[:,1]
        base_label, (heuristic_score, is_probability) = next(iter(heuristic.items()))
        if name != 'T001':
            base_label = 'Сортировка по сумме на дату среза'
        base_scores = heuristic_score.loc[test.index]
        intervals.append({'target':name, **paired_queue_interval(test.y,historic_scores,base_scores,test.tie)})
        for model, scores, probability in [(PRIOR,base_scores,is_probability),
                                           (CANDIDATE,historic_scores,True)]:
            measures = queue_metrics(test,scores,probability)
            metrics.append({'target':name,'model':model,'baseline_detail':base_label if model==PRIOR else '',**measures})

        x_deploy = x_new.loc[unseen.index].reindex(columns=x.columns,fill_value=0)
        p = fixed.predict_proba(x_deploy)[:,1]
        if save_snapshot is not None:
            save_snapshot(name, fixed, x_deploy, unseen.tie)
        # An operational queue only contains companies available at this evaluation date.
        queue_ids = queue(unseen,p,.10).index
        prediction = unseen[['as_of','tie','debt_rub']].assign(
            target=name, target_release=third, score=p, in_top_10=unseen.index.isin(queue_ids),
        )
        predictions.append(prediction.reset_index())
    output = pd.concat(predictions,ignore_index=True)
    assert not output.duplicated(['company_id','target']).any()
    count = output.groupby('target').agg(eligible=('company_id','size'),review_queue=('in_top_10','sum')).reset_index()
    count['as_of'] = second
    count['target_release'] = third
    return pd.DataFrame(metrics), output, count, coverage, pd.DataFrame(intervals)


def assess_forward(predictions, balances, release_metadata):
    """Score the previously frozen queue once a complete published archive can be joined."""
    official_domain = 'https://file.nalog.ru/opendata/7707329152-debtam/'
    expected_day = predictions.target_release.unique().item()
    assert release_metadata['complete_archive_scan'] is True
    assert release_metadata['publication'] == expected_day
    assert release_metadata['source_url'].startswith(official_domain)
    assert release_metadata['xml_count'] > 0 and release_metadata['documents'] > 0
    assert balances.company_id.is_unique
    assert balances.next_debt_rub.dropna().gt(0).all()
    joined = predictions.merge(balances[['company_id','next_debt_rub']],on='company_id',how='left',
                               indicator=True,validate='many_to_one')
    assert joined._merge.eq('both').all(), 'The checked cohort must contain all forecast companies'
    found = joined.next_debt_rub.notna()
    growth = joined.next_debt_rub - joined.debt_rub
    is_appearance = joined.target.eq('T001')
    is_any = joined.target.eq('T002 любой рост')
    material = growth.ge(99999.995) & growth.ge(joined.debt_rub * .25 - .005)
    joined['y'] = np.select([is_appearance,is_any],[found,found & growth.gt(.005)],default=found & material).astype(int)
    joined['value'] = 1.
    joined['lead'] = (pd.Timestamp(expected_day)-pd.to_datetime(joined.as_of)).dt.days
    rows=[]
    for name, part in joined.groupby('target'):
        assert set(queue(part,part.score,.10).index) == set(part.index[part.in_top_10])
        if part.y.nunique() != 2:
            rows.append({'target':name,'n':len(part),'positives':int(part.y.sum()),'state':'insufficient_outcomes'})
        else:
            rows.append({'target':name,'state':'evaluated',**queue_metrics(part,part.score)})
    return pd.DataFrame(rows)
