"""Export company features from the registry and published tax debt snapshots."""

import argparse
import csv
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import and_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from ..db import SessionLocal
from ..models import Company, DebtBalance, DebtRelease
from .repository import current_registry


COLUMNS = (
    'inn', 'cutoff_date', 'region_code', 'okved_main',
    'tax_debt_rub', 'previous_tax_debt_rub', 'tax_debt_delta_rub',
    'registry_as_of', 'registry_scope', 'debt_as_of', 'debt_published_on',
    'previous_debt_as_of', 'previous_debt_published_on',
)


def rubles(kopecks: int | None) -> str | None:
    return format(Decimal(kopecks).scaleb(-2), '.2f') if kopecks is not None else None


def export_features(db: Session, cutoff: date, destination: Path) -> int:
    registry = current_registry(db, as_of=cutoff)
    if registry is None:
        raise ValueError(f'В PostgreSQL нет среза реестра МСП на {cutoff} или раньше.')
    scope = 'full' if registry.files_read == registry.files_total else 'sample'

    # Keep one published version per date so a revision cannot become the previous period.
    releases = db.scalars(
        select(DebtRelease)
        .where(DebtRelease.as_of <= cutoff, DebtRelease.published_on <= cutoff)
        .distinct(DebtRelease.as_of)
        .order_by(DebtRelease.as_of.desc(), DebtRelease.published_on.desc(), DebtRelease.fingerprint)
        .limit(2)
    ).all()
    current = releases[0] if releases else None
    previous = releases[1] if len(releases) == 2 else None
    snapshot_dates = (
        current.as_of if current else None,
        current.published_on if current else None,
        previous.as_of if previous else None,
        previous.published_on if previous else None,
    )

    current_debt = aliased(DebtBalance)
    previous_debt = aliased(DebtBalance)
    companies = (
        select(
            Company.inn, Company.region_code, Company.okved_main,
            current_debt.total_kopecks, previous_debt.total_kopecks,
            current_debt.total_kopecks - previous_debt.total_kopecks,
        )
        .select_from(Company)
        .outerjoin(current_debt, and_(
            current_debt.inn == Company.inn,
            current_debt.release_id == (current.id if current else None),
        ))
        .outerjoin(previous_debt, and_(
            previous_debt.inn == Company.inn,
            previous_debt.release_id == (previous.id if previous else None),
        ))
        .where(Company.release_id == registry.id, Company.entity_type == 'legal_entity')
        .order_by(Company.inn)
        .execution_options(yield_per=1000)
    )

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    count = 0
    try:
        with NamedTemporaryFile(
            mode='w', encoding='utf-8', newline='', dir=destination.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream)
            writer.writerow(COLUMNS)
            for inn, region, okved, debt, prior, delta in db.execute(companies):
                writer.writerow((
                    inn, cutoff, region, okved, rubles(debt), rubles(prior), rubles(delta),
                    registry.as_of, scope, *snapshot_dates,
                ))
                count += 1
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description='Выгрузить признаки для модели риска банкротства')
    parser.add_argument('--as-of', required=True, type=date.fromisoformat, help='Дата расчёта YYYY-MM-DD')
    parser.add_argument('--output', required=True, type=Path, help='Путь к CSV-файлу')
    args = parser.parse_args()
    try:
        with SessionLocal.begin() as db:
            db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
            count = export_features(db, args.as_of, args.output)
    except ValueError as exc:
        parser.exit(1, f'{exc}\n')
    except OSError as exc:
        parser.exit(1, f'Не удалось сохранить CSV. {exc}\n')
    except SQLAlchemyError as exc:
        parser.exit(1, f'Не удалось прочитать PostgreSQL ({type(exc).__name__}). Проверьте DATABASE_URL и миграции.\n')
    print(f'Выгружено {count} строк в {args.output}.')


if __name__ == '__main__':
    main()
