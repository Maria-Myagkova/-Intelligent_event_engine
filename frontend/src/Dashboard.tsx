import { DateRangePicker } from './DateRangePicker'
import { MlDashboard } from './MlResults'
import type { DateRange } from './DateRangePicker'
import { useEffect, useRef, useState } from 'react'
import { Badge } from './Radar'
import { marketPublications } from './marketPublications'
import { actionFor, activityDate, dayAfter, dayKey, eventName, formatDay, periodStart, radarLink, radarStream } from './radarData'
import type { EventCard } from './radarData'
import type { EventWork } from './eventWork'
import { triggerCatalog } from './triggerCatalog'
import './dashboard.css'

const periods = [[30, 'За 30 дней'], [90, 'За 90 дней'], [180, 'За 180 дней']] as const
const stages = [
  { id: 'T051', title: 'Победа в закупке' },
  { id: 'T052', title: 'Подписание контракта' },
  { id: 'T102', title: 'Монтаж и пусконаладка' },
  { id: 'T103', title: 'Приёмка этапа или поставки' },
  { id: 'T058', title: 'Расторжение контракта' },
  { id: 'T059', title: 'Проверка записи в РНП' },
]
const catalogById = new Map(triggerCatalog.map(rule => [rule.id, rule]))
const groupById = new Map(triggerCatalog.map(rule => [
  rule.id, triggerCatalog.find(item => item.category === rule.category)?.id,
]))
const triggerId = (event: EventCard) => {
  const fallback = actionFor(event)?.rule.id
  return event.trigger_id || (fallback?.startsWith('T') ? fallback : undefined)
}
const number = new Intl.NumberFormat('ru-RU')
const shortDate = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'Europe/Moscow' })

const procurementIds = new Set(stages.map(node => node.id))
const snapshotTypes = new Set(['headcount_snapshot', 'financial_snapshot'])

function TriggerGraph({ events, pending }: { events: EventCard[]; pending: boolean }) {
  const [risk, setRisk] = useState(false)
  const [selected, setSelected] = useState('T052')
  const [eventId, setEventId] = useState('')
  const [search, setSearch] = useState('')
  const [showRecent, setShowRecent] = useState(false)
  const [limit, setLimit] = useState(6)
  const searchField = useRef<HTMLInputElement>(null)
  const query = search.trim().toLocaleLowerCase('ru')
  const ordered = [...events].sort((a, b) => Date.parse(activityDate(b)) - Date.parse(activityDate(a)))
  const current = ordered.find(event => event.id === eventId)
    ?? ordered.find(event => procurementIds.has(triggerId(event) ?? '')) ?? ordered[0]
  const options = ordered.filter(event => {
    const haystack = `${event.subject} ${eventName(event)} ${event.inn ?? ''} ${triggerId(event) ?? ''}`.toLocaleLowerCase('ru')
    return query.split(/\s+/).every(word => haystack.includes(word))
  })
  const procurement = current && (procurementIds.has(triggerId(current) ?? '') || current.event_type === 'procurement_notice')
  const currentId = current && triggerId(current)
  const currentRule = currentId && catalogById.get(currentId)
  const stage = stages.find(node => node.id === selected)!
  const rule = catalogById.get(selected)
  const catalogGroup = groupById.get(procurement ? selected : currentId ?? '')
  const marker = (id: string) => {
    if (pending) return '—'
    if (current && triggerId(current) === id && current.modality === 'fact') return 'Зафиксировано'
    if (risk && id === 'T058') return 'Сценарий'
    return 'Нет оценки'
  }

  return <section className="rm-panel rm-dashboard-panel" aria-labelledby="graph-title">
    <header className="rm-dashboard-section-head">
      <div><h2 id="graph-title">Граф триггеров</h2><p className="rm-meta">{procurement ? 'Поставка роботизированной линии' : 'Связи выбранного события'}</p></div>
    </header>
    <div className="rm-graph-controls">
      <label className="rm-filter-field"><span>Найти событие</span>
        <input ref={searchField} type="search" value={search} placeholder="Компания, ИНН или триггер"
          onChange={event => { setSearch(event.target.value); setShowRecent(false); setLimit(6) }} />
      </label>
      <button className="rm-secondary" type="button" aria-expanded={showRecent && !query} aria-controls="graph-results"
        disabled={pending} onClick={() => { setSearch(''); setShowRecent(!showRecent || Boolean(query)); setLimit(6) }}>
        {showRecent && !query ? 'Свернуть список' : 'Недавние события'}
      </button>
      {procurement && <button className="rm-secondary" type="button" aria-pressed={risk} onClick={() => {
        setRisk(!risk)
        setSelected(risk ? 'T052' : 'T058')
      }}>Что, если контракт расторгнут?</button>}
    </div>
    <div id="graph-results" hidden={!query && !showRecent} className="rm-graph-results">
      <p className="rm-meta" role="status">{pending ? 'Загружаем события…' : options.length
        ? `Найдено: ${number.format(options.length)}` : 'По этому запросу событий нет.'}</p>
      <ul>{options.slice(0, limit).map(event => (
        <li key={event.id}><button className="rm-graph-result" type="button"
          aria-pressed={current?.id === event.id} onClick={() => {
            setEventId(event.id)
            setRisk(false)
            setSelected(triggerId(event) ?? 'T051')
            setSearch('')
            setShowRecent(false)
            searchField.current?.focus({ preventScroll: true })
          }}>
          <span className="rm-stack"><strong>{event.subject}</strong><span>{eventName(event)}</span></span>
          <span className="rm-stack rm-graph-result-meta">
            <time className="rm-meta" dateTime={activityDate(event)}>{formatDay(activityDate(event))}</time>
            {triggerId(event) && <Badge>{triggerId(event)}</Badge>}
          </span>
        </button></li>
      ))}</ul>
      {options.length > limit && <button className="rm-secondary" type="button" onClick={() => setLimit(limit + 6)}>Показать ещё</button>}
    </div>
    {current && <div className="rm-graph-current" aria-live="polite">
      <span className="rm-meta">На графе</span>
      <strong>{current.subject} · {eventName(current)}</strong>
    </div>}
    {procurement ? <><div className="rm-trigger-graph" data-risk={risk}>
      <div className="rm-graph-flow">
        {stages.slice(0, 4).map((node, index) => <button key={node.id} type="button" className="rm-graph-node"
          data-muted={risk && index > 1} aria-pressed={selected === node.id} onClick={() => setSelected(node.id)}>
          <span className="rm-graph-node-head"><span className="rm-graph-code">{node.id}</span>
            <Badge>{marker(node.id)}</Badge></span>
          <strong>{node.title}</strong>
          <span className="rm-meta">{risk && index > 1 ? 'Вне ветки расторжения' : 'Исполнение'}</span>
        </button>)}
      </div>
      <div className="rm-graph-branch" aria-label="Ветка риска после подписания">
        {stages.slice(4).map(node => <button key={node.id} type="button" className="rm-graph-node rm-graph-risk"
          aria-pressed={selected === node.id} onClick={() => setSelected(node.id)}>
          <span className="rm-graph-node-head"><span className="rm-graph-code">{node.id}</span>
            <Badge>{marker(node.id)}</Badge></span>
          <strong>{node.title}</strong>
          <span className="rm-meta">Проверка риска</span>
        </button>)}
      </div>
      <p className="rm-meta">{risk
        ? 'При расторжении проверьте его основание. Наличие записи в реестре недобросовестных поставщиков подтверждается отдельно.'
        : 'Стрелки показывают возможные переходы. Вероятности по этому контракту не рассчитаны.'}</p>
    </div>
    <div className="rm-graph-detail">
      <h3>{selected} · {rule?.name ?? stage.title}</h3>
      {rule && <p className="rm-meta">{rule.condition}</p>}
    </div></> : current ? <div className="rm-trigger-graph">
      <ol className="rm-context-graph">
        <li><span className="rm-meta">{current.subject}</span><strong>{eventName(current)}</strong></li>
        <li><span className="rm-meta">Триггер</span><strong>{currentId ? `${currentId} · ${currentRule ? currentRule.name : actionFor(current)?.rule.name ?? 'Наблюдение'}` : 'Не определён'}</strong></li>
        <li><span className="rm-meta">Следующий шаг</span><strong>{actionFor(current)?.next ?? 'Открыть источник'}</strong></li>
      </ol>
      <p className="rm-meta">Вероятность для выбранного события не рассчитана.</p>
    </div> : <p className="rm-meta">{pending ? 'Загружаем события…' : 'События недоступны.'}</p>}
    {(current || catalogGroup) && <div className="rm-inline rm-graph-actions">
      {current && <a className="rm-primary" href={radarLink('events', current.id)}>Открыть событие</a>}
      {catalogGroup && <a className="rm-secondary" href={radarLink('catalog', catalogGroup)}>Открыть группу в каталоге</a>}
    </div>}
  </section>
}

function useDashboardEvents(since?: string, until?: string, retry = 0) {
  const [data, setData] = useState<{ events: EventCard[]; pending: boolean; failed: boolean }>({
    events: [], pending: true, failed: false,
  })

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const events = new Map(marketPublications.filter(event => {
      const date = Date.parse(activityDate(event))
      return (!since || date >= Date.parse(since)) && (!until || date < Date.parse(until))
    }).map(event => [event.id, event]))
    setData({ events: [], pending: true, failed: false })

    async function load() {
      const stream = radarStream({ since, until })
      let offset: number | null = 0
      let failed = false
      try {
        while (offset !== null && !signal.aborted) {
          const page = await stream(offset, signal)
          for (const event of page.items) events.set(event.id, event)
          offset = page.next
        }
      } catch {
        failed = true
      }
      if (!signal.aborted) setData({ events: [...events.values()], pending: false, failed })
    }

    void load()
    return () => controller.abort()
  }, [since, until, retry])

  return data
}

export function Dashboard({ today, work }: { today: string; work: ReadonlyMap<string, EventWork> }) {
  const [days, setDays] = useState<30 | 90 | 180>(90)
  const [range, setRange] = useState<DateRange | null>(null)
  const [retry, setRetry] = useState(0)
  const since = periodStart(range ? 1 : days, range?.from ?? today)
  const until = dayAfter(range?.to ?? today)
  const data = useDashboardEvents(since, until, retry)
  const all = useDashboardEvents(undefined, undefined, retry)
  const totalDays = Math.round((Date.parse(until) - Date.parse(since)) / 86_400_000)
  const bucketCount = Math.min(6, totalDays)

  const { pending, failed } = data
  const events = data.events.filter(event => !snapshotTypes.has(event.event_type))
  const metrics = [
    { label: 'События', value: events.length, caption: 'Без отчётных срезов' },
    { label: 'С рекомендацией', value: events.filter(event => actionFor(event)).length, caption: 'Продукты, риски и уточнения' },
    { label: 'В работе', value: events.filter(event => work.get(event.id)?.status === 'active').length, caption: 'По статусам в браузере' },
    { label: 'Завершено', value: events.filter(event => work.get(event.id)?.status === 'completed').length, caption: 'По итогам в браузере' },
  ]
  const buckets = Array.from({ length: bucketCount }, (_, index) => {
    const boundary = (position: number) => new Date(Date.parse(since) + Math.floor(position * totalDays / bucketCount) * 86_400_000).toISOString()
    const start = boundary(index)
    const end = boundary(index + 1)
    const count = events.filter(event => {
      const date = Date.parse(activityDate(event))
      return date >= Date.parse(start) && date < Date.parse(end)
    }).length
    return { start, count, label: shortDate.formatRange(new Date(start), new Date(Date.parse(end) - 1)) }
  })
  const max = Math.max(1, ...buckets.map(bucket => bucket.count))
  const counts = new Map<string, number>()
  for (const event of events) {
    const id = triggerId(event)
    if (id) counts.set(id, (counts.get(id) ?? 0) + 1)
  }
  const top = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 5)

  return <section aria-labelledby="dashboard-title">
    <header className="rm-title">
      <div><h1 id="dashboard-title">Дашборд</h1><p>События, триггеры и работа с сигналами</p></div>
      <div className="rm-filter-field"><span id="feed-period-label">Период статистики</span>
        <DateRangePicker value={range} days={days} today={today} options={periods}
          fallback={{ from: dayKey(new Date(periodStart(days, today))), to: today }} onApply={setRange}
          onPreset={period => { setDays(period); setRange(null) }} />
      </div>
    </header>
    {pending && <p className="rm-meta rm-dashboard-status" role="status">Загружаем статистику…</p>}
    {failed && <div className="rm-panel rm-empty rm-inline" role="alert">
      <span>Часть данных недоступна. Показаны записи, которые удалось загрузить.</span>
      <button className="rm-secondary" type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button>
    </div>}
    <dl className="rm-dashboard-metrics" aria-label="Метрики за выбранный период">
      {metrics.map(({ label, value, caption }) => <div className="rm-panel rm-dashboard-metric" key={label}>
        <dt>{label}</dt><dd><strong>{pending ? '—' : number.format(value)}</strong><span className="rm-meta">{caption}</span></dd>
      </div>)}
    </dl>
    <div className="rm-dashboard-charts">
      <section className="rm-panel rm-dashboard-panel">
        <h2>Динамика событий</h2>
        {!pending && <ul className="rm-dashboard-bars">
          {buckets.map(bucket => <li key={bucket.start}>
            <strong>{bucket.count}</strong>
            <span className="rm-dashboard-bar-track" aria-hidden="true"><span style={{ height: `${bucket.count / max * 100}%` }} /></span>
            <span className="rm-meta">{bucket.label}</span>
          </li>)}
        </ul>}
      </section>
      <section className="rm-panel rm-dashboard-panel">
        <h2>Частые триггеры</h2>
        {!pending && (top.length ? <ol className="rm-dashboard-top">
          {top.map(([id, count]) => <li key={id}>
            <Badge>{id}</Badge><span>{catalogById.get(id)?.name ?? events.find(event => triggerId(event) === id)?.action?.rule.name ?? 'Наблюдения'}</span>
            <strong>{number.format(count)}</strong>
          </li>)}
        </ol> : <p className="rm-meta">За этот период нет событий с указанным триггером.</p>)}
      </section>
    </div>
    <MlDashboard />
    <TriggerGraph events={all.events} pending={all.pending} />
    <p className="rm-meta rm-dashboard-status">Период с {formatDay(since)} по {formatDay(range?.to ?? today)}</p>
  </section>
}
