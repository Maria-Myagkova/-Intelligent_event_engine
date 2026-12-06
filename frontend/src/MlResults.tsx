import { useEffect, useState } from 'react'
import { api, sourceUrl } from './api'
import { formatDay } from './radarData'
import type { EventCard } from './radarData'

const targets = {
  material_growth: 'T002 · Существенный рост долга',
  appearance: 'T001 · Появление записи о долге',
}
type TaxTarget = keyof typeof targets

type MlBenchmark = {
  fns: { historical_from: string; historical_to: string; checks: number; baseline_hits: number; model_hits: number }
  publications: { count: number; rare_count: number; unconfirmed: number; before: number; after: number; manual_review: number }
}
type TaxQueue = {
  as_of: string; target_release: string; source_url: string; eligible: number; total: number
  items: { rank: number; company_id: string; score: number }[]
}
type TriggerBenchmark = {
  forecast_model: string
  items: {
    trigger_id: string; name: string; family: string; horizon_days: number
    n: number; positive: number; ap: number; precision_at_5pct: number
  }[]
}
const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })
const number = new Intl.NumberFormat('ru-RU')
const pageSize = 10

function ForecastQueue({ target }: { target: TaxTarget }) {
  const [offset, setOffset] = useState(0)
  const [attempt, setAttempt] = useState(0)
  const [queue, setQueue] = useState<TaxQueue | null>(null)
  const [error, setError] = useState(false)
  useEffect(() => {
    const request = new AbortController()
    setQueue(null)
    setError(false)
    const params = new URLSearchParams({ target, offset: String(offset), limit: String(pageSize) })
    void api<TaxQueue>(`/api/v1/radar/ml/fns-queue?${params}`, { signal: request.signal }).then(result => {
      if (!request.signal.aborted) setQueue(result)
    }).catch(() => {
      if (!request.signal.aborted) setError(true)
    })
    return () => request.abort()
  }, [target, offset, attempt])

  if (error) return <p className="rm-inline" role="alert">Налоговый прогноз недоступен.
    <button className="rm-secondary" type="button" onClick={() => setAttempt(value => value + 1)}>Повторить</button>
  </p>
  if (!queue) return <p className="rm-meta" role="status">Загружаем прогноз…</p>
  const link = sourceUrl(queue.source_url)
  return <>
    <p className="rm-meta">Прогноз от {formatDay(queue.as_of)} на выпуск ФНС от {formatDay(queue.target_release)}.
      В очереди {number.format(queue.total)} из {number.format(queue.eligible)} обезличенных компаний.</p>
    <div className="rm-ml-table-wrap">
      <table className="rm-ml-table" aria-label="Налоговая очередь по оценке CatBoost">
        <thead><tr><th scope="col">Место</th><th scope="col">ID в выборке</th><th scope="col">Оценка CatBoost</th></tr></thead>
        <tbody>{queue.items.map(row => <tr key={row.company_id}>
          <td>{row.rank}</td><td>{row.company_id}</td><td>{percent.format(row.score)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <div className="rm-inline rm-ml-pagination">
      <button className="rm-secondary" type="button" disabled={offset === 0}
        onClick={() => setOffset(value => value - pageSize)}>Назад</button>
      <span className="rm-meta" aria-live="polite">{offset + 1}–{offset + queue.items.length} из {queue.total}</span>
      <button className="rm-secondary" type="button" disabled={offset + pageSize >= queue.total}
        onClick={() => setOffset(value => value + pageSize)}>Дальше</button>
      {link && <a className="rm-meta" href={link} target="_blank" rel="noopener noreferrer">Выпуски ФНС ↗</a>}
    </div>
  </>
}

function TriggerBenchmarkPanel() {
  const [started, setStarted] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [report, setReport] = useState<TriggerBenchmark | null>(null)
  const [selected, setSelected] = useState('T001')
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!started) return
    const request = new AbortController()
    setError(false)
    void api<TriggerBenchmark>('/api/v1/radar/ml/trigger-benchmark', { signal: request.signal }).then(result => {
      if (!request.signal.aborted) setReport(result)
    }).catch(() => {
      if (!request.signal.aborted) setError(true)
    })
    return () => request.abort()
  }, [started, attempt])

  const trigger = report?.items.find(row => row.trigger_id === selected)
  return <details className="rm-ml-benchmark" onToggle={event => {
    if (event.currentTarget.open) setStarted(true)
  }}>
    <summary>Проверка 113 триггеров</summary>
    {error ? <p className="rm-inline" role="alert">Отчёт недоступен.
      <button className="rm-secondary" type="button" onClick={() => setAttempt(value => value + 1)}>Повторить</button>
    </p> : started && !report && <p className="rm-meta" role="status">Загружаем отчёт…</p>}
    {report && trigger && <>
      <p className="rm-meta">Проверка {report.forecast_model} на отложенных сценариях.</p>
      <label className="rm-ml-select">Триггер
        <select value={selected} onChange={event => setSelected(event.target.value)}>
          {report.items.map(row => <option value={row.trigger_id} key={row.trigger_id}>{row.trigger_id} · {row.name}</option>)}
        </select>
      </label>
      <div aria-live="polite">
        <p>{trigger.family} · Горизонт {trigger.horizon_days} дней</p>
        <p className="rm-meta">Срабатываний в тесте {number.format(trigger.positive)} из {number.format(trigger.n)}.
          {' '}AP {percent.format(trigger.ap)} · Точность в верхних 5% {percent.format(trigger.precision_at_5pct)}.</p>
      </div>
    </>}
  </details>
}

export function MlDashboard() {
  const [target, setTarget] = useState<TaxTarget>('material_growth')
  const [benchmark, setBenchmark] = useState<MlBenchmark | null>(null)
  useEffect(() => {
    const request = new AbortController()
    void api<MlBenchmark>('/api/v1/radar/ml/benchmark', { signal: request.signal }).then(result => {
      if (!request.signal.aborted) setBenchmark(result)
    }).catch(() => {})
    return () => request.abort()
  }, [])

  return <section className="rm-panel rm-dashboard-panel rm-ml" aria-labelledby="ml-queue-title">
    <header className="rm-dashboard-section-head">
      <h2 id="ml-queue-title">Налоговый прогноз</h2>
      <label className="rm-ml-select">Цель прогноза
        <select value={target} onChange={event => setTarget(event.target.value as TaxTarget)}>
          {Object.entries(targets).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
        </select>
      </label>
    </header>
    <ForecastQueue key={target} target={target} />
    {benchmark && <details className="rm-ml-benchmark">
      <summary>Как проверены модели</summary>
      <p>На переходе {formatDay(benchmark.fns.historical_from)} → {formatDay(benchmark.fns.historical_to)}
        {' '}CatBoost нашёл <strong>{benchmark.fns.model_hits} из {benchmark.fns.checks}</strong> существенных ростов долга.
        {' '}Сортировка по сумме нашла {benchmark.fns.baseline_hits} при том же лимите.</p>
      <p>В тесте на {benchmark.publications.count} публикациях проверка стадии сократила число ложных подтверждений
        {' '}с {benchmark.publications.before} до {benchmark.publications.after} на {benchmark.publications.unconfirmed} публикацию соответствующих типов.
        {' '}На ручную проверку направлено {benchmark.publications.manual_review} публикации.</p>
    </details>}
    <TriggerBenchmarkPanel />
  </section>
}

const articleTypes = new Set([
  'deployment', 'pilot_completed', 'investment_plan', 'expansion', 'support_awarded',
  'support_program', 'product_registry', 'product_announcement', 'business_expansion', 'industry_change',
])
const candidateLabels: Record<string, string> = {
  deployment: 'Внедрение', expansion: 'Запуск или расширение производства', pilot_completed: 'Завершённое испытание',
  investment_plan: 'План проекта', product_announcement: 'Анонс продукта', product_registry: 'Включение в реестр',
  support_awarded: 'Одобрение господдержки', support_program: 'Программа поддержки', no_target_event: 'Контекстная публикация',
  procurement_notice: 'Извещение о закупке', procurement_result: 'Итоги закупки', contract_signed: 'Подписание контракта',
}
type MlPublicationResult = { candidate: string; requires_review: boolean }

export function PublicationMl({ event }: { event: EventCard }) {
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<MlPublicationResult | null>(null)
  const [failed, setFailed] = useState(false)
  const title = event.title?.trim().slice(0, 600) ?? ''
  const excerpt = (event.evidence?.find(proof => proof.quote.trim() !== title)?.quote || event.description).slice(0, 1600)
  const enabled = articleTypes.has(event.event_type) && Boolean(title)
  useEffect(() => {
    if (!enabled || !attempt) return
    const request = new AbortController()
    setResult(null)
    setFailed(false)
    void api<MlPublicationResult>('/api/v1/radar/ml/publication', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, excerpt }), signal: request.signal,
    }).then(response => {
      if (!request.signal.aborted) setResult(response)
    }).catch(() => {
      if (!request.signal.aborted) setFailed(true)
    })
    return () => request.abort()
  }, [title, excerpt, attempt, enabled])

  if (!enabled) return null
  return <section className="rm-panel rm-ml-publication" aria-labelledby="ml-publication-title">
    <h2 id="ml-publication-title">Разбор публикации</h2>
    {!attempt || failed ? <button className="rm-secondary" type="button" onClick={() => setAttempt(value => value + 1)}>
      {failed ? 'Повторить анализ' : 'Проверить стадию моделью'}
    </button> : !result && <p className="rm-meta" role="status">Проверяем стадию…</p>}
    {failed && <p className="rm-meta" role="alert">Распознавание временно недоступно.</p>}
    {result && <div role="status">
      <p>Предложенный тип <strong>{candidateLabels[result.candidate] ?? 'Контекстная публикация'}</strong></p>
      <p className="rm-meta">{result.requires_review ? 'Стадия требует ручной проверки по источнику.'
        : 'Сверьте дату, стадию и роль компании с источником.'}</p>
    </div>}
  </section>
}
