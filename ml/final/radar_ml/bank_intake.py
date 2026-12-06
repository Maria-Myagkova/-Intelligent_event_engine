"""Validate time-stamped bank labels before evaluation on an operational export."""
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .structured import bank_tasks, fit_task

KEY = ['company_id','as_of']
FEATURES = ['split','role','reporting_year','annual_income_rub','annual_expenses_rub','employees',
            'signed_contracts_90d_count','signed_contracts_90d_rub','planned_equipment_rub',
            'documented_support_90d_rub','fns_debt_disclosed','fns_published_debt_rub','fns_debt_delta_pct',
            'cash_balance_rub','loan_balance_rub','scheduled_debt_service_90d_rub','max_days_past_due_asof',
            'receivables_cycle_days']
OUTCOMES = ['window_end','labels_available_on','financing_need_90d','financing_need_on','financing_need_rub',
            'new_arrears_30plus_90d','new_arrears_30plus_on']
FILES = ('bank_features.csv','bank_outcomes.csv','bank_manifest.json')


def require(condition, reason):
    if not bool(condition):
        raise ValueError(reason)


def typed_day(frame, column):
    dates = pd.to_datetime(frame[column],format='%Y-%m-%d',errors='raise')
    require(dates.notna().all(),f'Укажите дату в поле {column}.')
    return dates


def bank_input_checks(features, labels, manifest):
    """Keep incomplete observation windows out of the set of measured outcomes."""
    kind = manifest['origin_type']
    require(kind in {'bank_operational_export','simulated_scenarios'},'Укажите тип источника выгрузки.')
    require(bool(str(manifest['dataset_id']).strip()),'Укажите идентификатор выпуска.')
    require(set([*KEY,*FEATURES,'features_available_on']).issubset(features.columns),'Проверьте поля признаков.')
    require(set([*KEY,*OUTCOMES,'complete_90d','financing_evidence_id','arrears_evidence_id']).issubset(labels.columns),
            'Проверьте поля исходов и полноты окна.')
    require(not features.duplicated(KEY).any() and not labels.duplicated(KEY).any(),'Повтор ИД компании и даты.')
    require(features.company_id.notna().all() and labels.company_id.notna().all(),'Требуются обезличенные ID компаний.')
    require(features.role.notna().all(),'Укажите роль каждой компании.')
    feature_as_of = typed_day(features,'as_of')
    require((typed_day(features,'features_available_on') <= feature_as_of).all(),
            'Есть признаки, доступные после даты прогноза.')
    outcome_as_of = typed_day(labels,'as_of')
    cutoff = pd.Timestamp(manifest['observed_through'])
    require(pd.notna(cutoff),'Укажите дату окончания наблюдения набора.')
    window = typed_day(labels,'window_end')
    require(((window-outcome_as_of).dt.days==90).all(),'Исход должен проверяться за 90 дней.')
    complete_flag = pd.to_numeric(labels.complete_90d,errors='raise')
    require(complete_flag.isin([0,1]).all(),'Полнота наблюдения должна быть 0 или 1.')
    complete = complete_flag.eq(1)
    require((window[complete] <= cutoff).all(),'Отмеченное полным окно ещё продолжается.')
    require(labels[['financing_need_90d','new_arrears_30plus_90d']].loc[~complete].isna().all().all(),
            'Неполное наблюдение хранится с пустой меткой.')
    known = labels.loc[complete].copy()
    known_date = typed_day(known,'labels_available_on')
    require((known_date.ge(window[complete])&known_date.le(cutoff)).all(),
            'Проверьте даты доступности меток 90-дневного окна.')
    block = features.merge(labels[KEY],on=KEY,how='outer',indicator=True,validate='one_to_one')
    require(block._merge.eq('both').all(),'Признаки и исходы должны охватывать одинаковые срезы.')
    complete_features = features.merge(known[KEY],on=KEY,how='inner',validate='one_to_one')
    require(len(known)>0,'Требуются завершённые 90-дневные наблюдения.')
    require(set(complete_features.split)=={'train','validation','test'},'Укажите обучение, валидацию и тест.')
    require(complete_features.groupby('company_id').split.nunique().max()==1,
            'Компания попала в разные части оценки.')
    numeric = [col for col in FEATURES if col not in {'split','role'}]
    for key in numeric:
        complete_features[key] = pd.to_numeric(complete_features[key],errors='raise')
    for needed in ('annual_income_rub','signed_contracts_90d_count','signed_contracts_90d_rub',
                   'planned_equipment_rub','scheduled_debt_service_90d_rub','cash_balance_rub','loan_balance_rub',
                   'max_days_past_due_asof','fns_debt_disclosed','receivables_cycle_days'):
        require(np.isfinite(complete_features[needed]).all(),f'Для проверки эвристики заполните {needed}.')
    require(complete_features.loan_balance_rub.ge(0).all() and complete_features.max_days_past_due_asof.ge(0).all(),
            'Остаток кредита и дни просрочки должны быть неотрицательными.')
    require(known.financing_need_90d.isin([0,1]).all(),'Для полного наблюдения по потребности укажите 0 или 1.')
    require(known.new_arrears_30plus_90d.dropna().isin([0,1]).all(),'Проверьте метку просрочки.')
    for binary, day, proof in [('financing_need_90d','financing_need_on','financing_evidence_id'),
                               ('new_arrears_30plus_90d','new_arrears_30plus_on','arrears_evidence_id')]:
        matched = known[binary].eq(1)
        require(known[day].notna().eq(matched).all() and known.loc[matched,proof].fillna('').str.strip().ne('').all(),
                f'Положительным меткам {binary} нужны дата и идентификатор подтверждения.')
        typed_day(known.loc[matched],day)
    require(known.loc[known.financing_need_90d.eq(1),'financing_need_rub'].gt(0).all(),
            'Для покрытия суммы нужна положительная сумма подтверждённой потребности.')
    joined = complete_features[[*KEY,'split']].merge(known[[*KEY,'labels_available_on']],on=KEY,validate='one_to_one')
    for a,b in [('train','validation'),('validation','test')]:
        require(joined.loc[joined.split.eq(a),'labels_available_on'].max()<joined.loc[joined.split.eq(b),'as_of'].min(),
                'Метки прошлого блока должны быть доступны до даты следующего блока.')
    return complete_features[[*KEY,*FEATURES]], known[[*KEY,*OUTCOMES]], {
        'origin_type':kind, 'dataset_id':manifest['dataset_id'], 'input_snapshots':len(features),
        'complete_snapshots':len(known), 'incomplete_snapshots_excluded':int((~complete).sum()),
        'complete_companies':int(complete_features.company_id.nunique()),
    }


def evaluate_bank_if_available(folder):
    inputs = [folder / name for name in FILES]
    present = [f.is_file() for f in inputs]
    if not any(present):
        return {'state':'awaiting_operational_export'}, pd.DataFrame()
    require(all(present),'Для оценки нужны два CSV и описание происхождения выгрузки.')
    metadata = json.loads(inputs[2].read_text(encoding='utf-8'))
    for path in inputs[:2]:
        require(metadata['sha256'][path.name] == sha256(path.read_bytes()).hexdigest(),
                f'Контрольная сумма {path.name} не совпадает с описанием набора.')
    features, labels = (pd.read_csv(x,dtype={'company_id':str, 'financing_evidence_id':str,'arrears_evidence_id':str}) for x in inputs[:2])
    clean, truth, audit = bank_input_checks(features,labels,metadata)
    tasks = bank_tasks(clean,truth)
    tables = []
    for name,panel,x,heuristics in tasks:
        counts = [panel.loc[panel.split.eq(k),'y'].nunique() for k in ('train','validation','test')]
        if counts != [2,2,2]:
            audit[f'{name}_state'] = 'insufficient_outcomes'
            continue
        scores, _ = fit_task(name,panel,x,heuristics)
        tables.append(scores.assign(origin_type=audit['origin_type'], dataset_id=audit['dataset_id']))
        audit[f'{name}_state'] = 'evaluated'
    audit['state'] = 'checked_bank_export' if metadata['origin_type']=='bank_operational_export' else 'checked_simulation'
    return audit, pd.concat(tables,ignore_index=True) if tables else pd.DataFrame()
