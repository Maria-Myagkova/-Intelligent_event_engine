import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import { formatDay } from './radarData'

type Company = {
  company_id: string
  as_of: string
  cohort: string
  sector: string
  archived_scores: { opportunity: number; risk: number } | null
}
type DatasetPage = {
  total: number
  dataset_size: number
  archived_scores_count: number
  cohorts: string[]
  items: Company[]
}
type Snapshot = Company & {
  priority: { opportunity: { score_1_100: number | null }; risk: { score_1_100: number | null } }
  features: Record<string, number | null>
  triggers: { trigger_id: string; name: string; status: string; score_1_100: number | null; forecast_model: string }[]
  news: { document_id: string; text: string; published_at: string }[]
  simulated_outcomes: { financing_need_day: number; adverse_event_day: number }
}

const limit = 20
const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })
const roubles = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB', maximumFractionDigits: 0 })
const cohortNames: Record<string, string> = {
  train: 'Обучение', select: 'Выбор моделей', calibrate: 'Калибровка', weights: 'Обучение весов',
  weight_select: 'Выбор весов', test: 'Тест', stress: 'Стресс-тест',
}
const sectorNames: Record<string, string> = {
  robotics: 'Робототехника', automation: 'Автоматизация', components: 'Компоненты',
  service: 'Сервис', medtech: 'Медтехника', other: 'Другой сегмент',
}
const features = [
  ['company_age_years', 'Возраст компании, лет', number],
  ['annual_revenue_rub', 'Годовая выручка', roubles],
  ['revenue_yoy', 'Изменение выручки за год', percent],
  ['tax_debt_to_revenue', 'Налоговая задолженность к выручке', percent],
  ['current_ratio', 'Коэффициент текущей ликвидности', number],
  ['orders_yoy', 'Изменение заказов за год', percent],
  ['employees_yoy', 'Изменение численности за год', percent],
  ['open_project_count', 'Открытые проекты', number],
  ['own_funds_share', 'Доля собственных средств', percent],
  ['budget_gap_share', 'Доля дефицита бюджета', percent],
] as const
const triggerStatus: Record<string, string> = {
  confirmed_fact: 'Подтверждённое наблюдение', unverified_candidate: 'На проверке',
  forecast: 'Прогноз', missing_source: 'Недостаточно данных',
}

function SnapshotDetail({ company }: { company: Snapshot }) {
  const withData = company.triggers.filter(trigger => trigger.status !== 'missing_source').length
  return <section aria-labelledby="synthetic-company-title">
    <h2 id="synthetic-company-title">{company.company_id}</h2>
    <p className="rm-meta">{sectorNames[company.sector]} · {cohortNames[company.cohort]} · Срез на {formatDay(company.as_of)}</p>
    <h3>Пересчитанные приоритеты</h3>
    <dl className="rm-rule-details">
      <div><dt>Проверить потребность в финансировании</dt><dd>{company.priority.opportunity.score_1_100 ?? 'Недостаточно данных'}</dd></div>
      <div><dt>Проверить риск</dt><dd>{company.priority.risk.score_1_100 ?? 'Недостаточно данных'}</dd></div>
    </dl>
    <details>
      <summary>Признаки компании</summary>
      <dl className="rm-rule-details">{features.map(([id, label, formatter]) => {
        const value = company.features[id]
        return <div key={id}><dt>{label}</dt><dd>{value == null ? 'Нет данных' : formatter.format(value)}</dd></div>
      })}</dl>
    </details>
    <details>
      <summary>Триггеры с данными ({withData} из {company.triggers.length})</summary>
      <dl className="rm-rule-details">{company.triggers.filter(trigger => trigger.score_1_100 !== null).map(trigger => (
        <div key={trigger.trigger_id}>
          <dt>{trigger.trigger_id} · {trigger.name}</dt>
          <dd>{trigger.score_1_100} · {triggerStatus[trigger.status] ?? trigger.status}</dd>
        </div>
      ))}</dl>
    </details>
    {company.news.length > 0 && <details>
      <summary>Синтетические публикации на дату среза ({company.news.length})</summary>
      <div>{company.news.map(item => <article key={item.document_id}>
        <p className="rm-meta">{formatDay(item.published_at)}</p><p>{item.text}</p>
      </article>)}</div>
    </details>}
    <details>
      <summary>Смоделированные исходы для проверки</summary>
      <p className="rm-meta">Показаны отдельно от пересчитанных приоритетов.</p>
      <dl className="rm-rule-details">
        <div><dt>Потребность в финансировании</dt><dd>{company.simulated_outcomes.financing_need_day
          ? `Через ${company.simulated_outcomes.financing_need_day} дн.` : 'Не возникла в окне наблюдения'}</dd></div>
        <div><dt>Неблагоприятное событие</dt><dd>{company.simulated_outcomes.adverse_event_day
          ? `Через ${company.simulated_outcomes.adverse_event_day} дн.` : 'Не возникло в окне наблюдения'}</dd></div>
      </dl>
    </details>
  </section>
}

export function SyntheticDataset({ requestedCompanyId = '' }: { requestedCompanyId?: string }) {
  const [page, setPage] = useState<DatasetPage>()
  const [cohort, setCohort] = useState(requestedCompanyId ? '' : 'test')
  const [search, setSearch] = useState(requestedCompanyId)
  const [query, setQuery] = useState(requestedCompanyId)
  const [offset, setOffset] = useState(0)
  const [id, setId] = useState(requestedCompanyId)
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [listError, setListError] = useState('')
  const [scoreError, setScoreError] = useState('')
  const scoreRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (snapshot || scoreError) scoreRef.current?.scrollIntoView({ block: 'start' })
  }, [snapshot, scoreError])

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset), query })
    if (cohort) params.set('cohort', cohort)
    setPage(undefined)
    setListError('')
    void api<DatasetPage>(`/api/v1/radar/priority/synthetic?${params}`, { signal }).then(data => {
      if (!signal.aborted) setPage(data)
    }).catch(error => { if (!signal.aborted) setListError(error.message) })
    return () => controller.abort()
  }, [cohort, offset, query])

  useEffect(() => {
    setSnapshot(undefined)
    setScoreError('')
    if (!id) return
    const controller = new AbortController()
    const { signal } = controller
    void api<Snapshot>(`/api/v1/radar/priority/synthetic/${encodeURIComponent(id)}`, { signal }).then(data => {
      if (!signal.aborted) setSnapshot(data)
    }).catch(error => { if (!signal.aborted) setScoreError(error.message) })
    return () => controller.abort()
  }, [id])

  return <section className="rm-synthetic" aria-labelledby="synthetic-title">
    <h2 id="synthetic-title">Синтетические компании</h2>
    {page && <p className="rm-meta">В архиве {number.format(page.dataset_size)} компаний.
      {' '}Для {number.format(page.archived_scores_count)} тестовых компаний сохранены баллы для сверки.</p>}
    <form className="rm-inline" onSubmit={event => {
      event.preventDefault()
      setOffset(0)
      setId('')
      setQuery(search.trim())
    }}>
      <label>Выборка <select value={cohort} onChange={event => {
        setCohort(event.target.value)
        setOffset(0)
        setId('')
      }}>
        <option value="">Все выборки</option>
        {(page?.cohorts ?? Object.keys(cohortNames)).map(name =>
          <option value={name} key={name}>{cohortNames[name] ?? name}</option>
        )}
      </select></label>
      <label>ID компании <input type="search" value={search} maxLength={32}
        placeholder="SYN-PSB-022901" onChange={event => setSearch(event.target.value)} /></label>
      <button className="rm-secondary" type="submit">Найти</button>
    </form>
    {listError && <p role="alert">{listError}</p>}
    {!page && !listError && <p role="status">Загружаем компании…</p>}
    {page && page.total === 0 && <p>Компании по этому запросу не найдены.</p>}
    {page && page.total > 0 && <>
      <div className="rm-synthetic-overflow">
        <table className="rm-synthetic-table">
          <thead><tr><th>Компания</th><th>Сегмент</th><th>Дата среза</th><th>Финансирование</th><th>Риск</th></tr></thead>
          <tbody>{page.items.map(row => <tr key={row.company_id}>
            <td><button className={id === row.company_id ? 'rm-primary' : 'rm-secondary'}
              type="button" aria-pressed={id === row.company_id} onClick={() => setId(row.company_id)}>
              {row.company_id}
            </button></td>
            <td>{sectorNames[row.sector] ?? row.sector}</td><td>{formatDay(row.as_of)}</td>
            <td>{row.archived_scores?.opportunity ?? '—'}</td><td>{row.archived_scores?.risk ?? '—'}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="rm-meta">В таблице показаны сохранённые баллы. Нажмите на компанию, чтобы пересчитать их из исходных признаков.</p>
      <div className="rm-inline" aria-label="Страницы датасета">
        <button className="rm-secondary" type="button" disabled={offset === 0}
          onClick={() => setOffset(Math.max(0, offset - limit))}>Назад</button>
        <span>{offset + 1}–{Math.min(page.total, offset + limit)} из {number.format(page.total)}</span>
        <button className="rm-secondary" type="button" disabled={offset + limit >= page.total}
          onClick={() => setOffset(offset + limit)}>Дальше</button>
      </div>
    </>}
    {id && <div ref={scoreRef}>
      {scoreError && <p role="alert">{scoreError}</p>}
      {!snapshot && !scoreError && <p role="status">Пересчитываем {id}…</p>}
      {snapshot && <SnapshotDetail company={snapshot} />}
    </div>}
  </section>
}
