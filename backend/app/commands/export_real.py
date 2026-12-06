"""Export public observations, next-release risk labels and a manager review queue."""
import argparse
import csv
from datetime import datetime, date, timedelta
from decimal import Decimal
import json
from pathlib import Path

from backend.app.domain.models import MSK, source_evidence, source_links
from backend.app.repositories.store import Store


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_jsonl(path, rows):
    with path.open('w', encoding='utf-8') as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + '\n')


def debt_panel(observations, releases):
    balances = {(event.url, event.company.inn): event.facts['total_amount']
                for event, _, _ in observations if event.kind == 'tax_debt' and event.company}
    releases = sorted((row for row in releases if row['source_as_of'] and row['published_at'] and row['xml_files']),
                      key=lambda row: (row['source_as_of'], row['published_at']))
    for previous, next_release in zip(releases, releases[1:]):
        if previous['source_as_of'] >= next_release['source_as_of']:
            continue
        previous_inns = set(previous['observed_inns'])
        next_inns = set(next_release['observed_inns'])
        current_source = source_links(previous['source_url'])
        next_source = source_links(next_release['source_url'])
        for inn in sorted(set(previous['scanned_inns']) & set(next_release['scanned_inns'])):
            before = balances.get((previous['source_url'], inn))
            after = balances.get((next_release['source_url'], inn))
            # The presence of an INN is observed; absence is never assigned a zero balance.
            growth = Decimal(after) - Decimal(before) if before is not None and after is not None else None
            yield {'inn': inn, 'observed_on': previous['source_as_of'], 'available_on': previous['published_at'],
                   'label_known_on': next_release['published_at'], 'next_observed_on': next_release['source_as_of'],
                   'current_listed': int(inn in previous_inns), 'next_listed': int(inn in next_inns),
                   'debt': before, 'next_published_balance': after,
                   'debt_appeared': int(inn in next_inns and bool(after)) if inn not in previous_inns else None,
                   'debt_grew': int(growth > 0) if growth is not None else None,
                   'debt_grew_material': int(growth >= max(Decimal(before) * Decimal('0.25'), 100_000)) if growth is not None else None,
                   'current_source_url': current_source['url'], 'next_source_url': next_source['url'],
                   'current_release_url': current_source.get('release_url'), 'next_release_url': next_source.get('release_url')}


def export(store, out):
    out.mkdir(parents=True, exist_ok=True)
    all_observations = [row for row in store.observations() if not row[0].demo_case]
    companies = store.companies()
    observations = []
    for event, observed, changed in all_observations:
        available = max(event.published, datetime.fromisoformat(changed).astimezone(MSK).date().isoformat())
        observations.append({'id': event.key, 'inn': event.company.inn if event.company else None,
                             'title': event.title, 'candidate_event_type': event.kind, 'candidate_stage': event.stage,
                             'published_on': event.published, 'occurred_on': event.occurred,
                             'first_seen_at': observed, 'available_on': available,
                             'source': event.source, **source_links(event.url), 'evidence': source_evidence(event.evidence),
                             'facts': event.facts, 'annotation_status': 'registry_record' if event.kind in {
                                 'tax_debt', 'tax_debt_appeared', 'tax_debt_change', 'financial_snapshot',
                                 'tax_debt_decreased', 'tax_offence', 'headcount_snapshot', 'grant_support',
                                 'support_observed', 'procurement_notice'} else 'review_pending'})
    write_jsonl(out / 'public_observations.jsonl', observations)
    coverage = store.folder / 'fns-debt-coverage.json'
    releases = json.loads(coverage.read_text(encoding='utf8')) if coverage.exists() else []
    panel = list(debt_panel(all_observations, releases))
    fields = ['inn', 'observed_on', 'available_on', 'label_known_on', 'next_observed_on', 'current_listed',
              'next_listed', 'debt', 'next_published_balance', 'debt_appeared', 'debt_grew', 'debt_grew_material',
              'current_source_url', 'next_source_url', 'current_release_url', 'next_release_url']
    write_csv(out / 'fns_debt_next_release.csv', fields, panel)
    market_inputs = {event['id']: event for event in observations if event['inn'] in companies}
    reviews = []
    for card in store.events(since=(datetime.now(MSK).date() - timedelta(days=120)).isoformat()):
        action = card['action']
        if card['lane'] != 'ready' or card['id'] not in market_inputs:
            continue
        if action and action['kind'] in {'offer', 'hypothesis', 'clarify'}:
            products = action['products'] or [{}]
        elif card['event_type'] in {'grant_support', 'investment_plan', 'contract_signed', 'deployment', 'expansion', 'pilot_completed'}:
            products = [{}]
        else:
            continue
        source = market_inputs[card['id']]
        for product in products:
            reviews.append({'event_id': card['id'], 'inn': card['inn'], 'event_type': card['event_type'],
                            'as_of': source['available_on'], 'review_due_on': (date.fromisoformat(source['available_on']) + timedelta(days=90)).isoformat(),
                            'source_url': source['url'], 'product_id': product.get('id'), 'rule_priority': product.get('priority')})
    write_csv(out / 'manager_review_queue.csv', ['event_id', 'inn', 'event_type', 'as_of', 'review_due_on', 'source_url',
              'product_id', 'rule_priority', 'checked_on', 'need_outcome', 'confirmed_amount_rub', 'matched_product_id',
              'offered_on', 'accepted_on', 'evidence_ref'], reviews)
    report = {'observations': len(observations), 'companies': len(companies), 'fns_transitions': len(panel),
              'manager_review_candidates': len(reviews), 'confirmed_manager_outcomes': 0}
    (out / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=Path('data/mvp'))
    parser.add_argument('--out', type=Path, default=Path('data/real-training'))
    args = parser.parse_args()
    if not (args.data_dir / 'radar.sqlite3').is_file():
        parser.error('Сначала запустите сбор или укажите существующий каталог с базой')
    print(json.dumps(export(Store(args.data_dir), args.out), ensure_ascii=False))


if __name__ == '__main__':
    main()
