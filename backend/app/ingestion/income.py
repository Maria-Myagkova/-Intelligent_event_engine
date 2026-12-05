"""Annual FNS income/expense disclosures for companies already observed by Radar."""
from datetime import datetime, time
from pathlib import Path

from sqlalchemy import select

from ..models import Company, RadarAssessment, SourceRecord
from ..verification import valid_inn
from .fns import MOSCOW, archive_file, kopecks, members, passport, read_day, records
from .repository import Incoming, current_registry, digest, save_record

INCOME = '7707329152-revexp'


def parse_income(filename, node, publication):
    taxpayer, amounts = node.find('СведНП'), node.find('СведДохРасх')
    if taxpayer is None or amounts is None or read_day(node.attrib['ДатаДок']) != publication:
        raise ValueError('Unexpected annual income disclosure')
    inn = taxpayer.attrib['ИННЮЛ']
    if not valid_inn(inn):
        raise ValueError('Invalid taxpayer identity')
    return inn, {
        'company_name': taxpayer.attrib['НаимОрг'], 'income_kopecks': kopecks(amounts.attrib['СумДоход']),
        'expense_kopecks': kopecks(amounts.attrib['СумРасход']),
        'source_as_of': read_day(node.attrib['ДатаСост']).isoformat(),
        'published_on': publication.isoformat(), 'xml_file': filename, 'record_id': node.attrib['ИдДок'],
        'measure': 'total_income_and_expenses', 'currency': 'RUB',
    }


def load_income(db, client, settings, checkpoint, initial_snapshot, now):
    watched = set(db.scalars(select(SourceRecord.inn).where(SourceRecord.inn.is_not(None))))
    watched.update(db.scalars(select(RadarAssessment.inn).where(RadarAssessment.inn.is_not(None))))
    release = current_registry(db)
    if release:
        watched.update(db.scalars(select(Company.inn).where(Company.release_id == release.id)))
    watched = {inn for inn in watched if len(inn) == 10 and valid_inn(inn)}
    day, url, _ = passport(client, INCOME)[0]
    marker = {'url': url, 'watched': digest(sorted(watched))}
    if marker == checkpoint:
        return marker, {'watched_companies': len(watched), 'unchanged': True, 'new_records': 0}
    added = scanned = matched = 0
    with archive_file(client, url, Path(settings.source_data_dir)) as archive:
        for filename, node in records(archive, members(archive)):
            scanned += 1
            taxpayer = node.find('СведНП')
            if taxpayer is None or taxpayer.get('ИННЮЛ') not in watched:
                continue
            inn, facts = parse_income(filename, node, day)
            matched += 1
            body = (facts['company_name'] + ', ИНН ' + inn + '. Доходы и расходы по раскрытию ФНС'
                    + ' на ' + facts['source_as_of'] + '.')
            added += save_record(db, 'fns_income', Incoming(
                external_id=facts['source_as_of'] + ':' + inn, kind='annual_income', title=body[:250],
                text=body, source_url=url, fetch_url=url, mime_type='application/xml', inn=inn,
                source_as_of=read_day(node.attrib['ДатаСост']),
                published_at=datetime.combine(day, time(), tzinfo=MOSCOW), facts=facts,
                raw={'xml_file': filename, 'record_id': facts['record_id']},
            ), initial_snapshot)
    return marker, {'watched_companies': len(watched), 'rows_scanned': scanned, 'matched_companies': matched,
                    'new_records': added, 'published_on': day.isoformat(), 'url': url}
