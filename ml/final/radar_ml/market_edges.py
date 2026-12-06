"""Summarize checked document pairs independently of the company's priority score."""
import pandas as pd


def market_link_summary(records, trigger_snapshot):
    links = records.copy()
    assert links.case_id.is_unique
    assert links.first_source.str.startswith('https://').all() and links.second_source.str.startswith('https://').all()
    assert not links.first_source.eq(links.second_source).any()
    rules = {row['rule']:row['max_days'] for row in trigger_snapshot['relationships']}
    populated = set(links.candidate_edge.dropna())
    assert populated.issubset(rules)
    first = pd.to_datetime(links.first_published,format='%Y-%m-%d')
    second = pd.to_datetime(links.second_published,format='%Y-%m-%d')
    links['publication_pause_days'] = (second-first).dt.days
    assert links.publication_pause_days.gt(0).all()
    links['fetch_both_documents'] = links.first_fetch_ok.eq(1) & links.second_fetch_ok.eq(1)
    links['max_lag_days_by_rule'] = links.candidate_edge.map(rules).astype('Int64')
    links['event_gap_days'] = (pd.to_datetime(links.second_event) - pd.to_datetime(links.first_latest_event)).dt.days.astype('Int64')
    links['audit_status'] = 'Недостаточно реквизитов стадий и дат'
    links.loc[links.candidate_edge.isna(),'audit_status'] = 'Хронология проекта подтверждена источниками'
    return links[['case_id','project','first_fact','first_published','first_source','second_fact','second_published',
                  'second_source','publication_pause_days','candidate_edge','max_lag_days_by_rule',
                  'event_gap_days','fetch_both_documents','audit_status','reason']]
