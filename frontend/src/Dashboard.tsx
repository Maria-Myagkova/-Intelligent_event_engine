import { DateRangePicker } from './DateRangePicker'
import type { DateRange } from './DateRangePicker'
import { useEffect, useState } from 'react'
import { Badge } from './Radar'
import { marketPublications } from './marketPublications'
import { actionFor, actionHeading, actionKindLabels, activityDate, dayAfter, dayKey, formatDay, periodStart, radarLink, radarStream } from './radarData'
import type { EventCard } from './radarData'
import type { EventWork } from './eventWork'
import { triggerCatalog } from './triggerCatalog'
import { dashboardAnalytics } from './dashboardAnalytics'
import { TriggerGraph } from './TriggerGraph'
import { eventTriggerId as triggerId } from './triggerGraphData'
import './dashboard.css'
import './triggerGraph.css'

const periods = [[30, 'За 30 дней'], [90, 'За 90 дней'], [180, 'За 180 дней']] as const
const catalogById = new Map(triggerCatalog.map(rule => [rule.id, rule]))
const number = new Intl.NumberFormat('ru-RU')
const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 0 })
const shortDate = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'Europe/Moscow' })

const snapshotTypes = new Set(['headcount_snapshot', 'financial_snapshot'])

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
  const analytics = dashboardAnalytics(events, work)
  const metrics = [
    { label: 'События', value: events.length, caption: 'Без отчётных срезов' },
    { label: 'С рекомендацией', value: events.filter(event => actionFor(event)).length, caption: 'Продукты, риски и уточнения' },
    { label: 'В работе', value: analytics.active, caption: 'Взяты в работу менеджером' },
    { label: 'Завершено', value: analytics.completed, caption: 'Зафиксирован итог работы' },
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
      <div><h1 id="dashboard-title">Дашборд</h1><p>Возможности для бизнеса и работа с событиями</p></div>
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
    <section className="rm-daily-focus" aria-labelledby="focus-title" aria-busy={pending}>
      <div className="rm-focus-copy"><span className="rm-eyebrow">Фокус менеджера</span>
        <h2 id="focus-title">{pending ? 'Готовим обзор событий' : analytics.queue.length
          ? <>Новые рекомендации <span>{number.format(analytics.queue.length)}</span></> : analytics.recommendationCount ? 'Все рекомендации разобраны' : 'Нет рекомендаций за период'}</h2>
        <p>{pending ? 'Собираем рекомендации за выбранный период.' : analytics.queue.length
          ? `${analytics.urgent ? `Срочных: ${number.format(analytics.urgent)}. ` : ''}Начните с проверки фактов и следующего шага.`
          : events.length ? 'Взятые в работу события и их итоги доступны в ленте и истории.' : 'За выбранный период событий нет. Выберите другой период.'}</p>
      </div>
      <a className="rm-primary rm-focus-link" href={radarLink('events', pending ? undefined : analytics.queue[0]?.id)}>
        {pending || !analytics.queue.length ? 'Открыть ленту' : 'Открыть рекомендацию'}<span aria-hidden="true">↗</span>
      </a>
    </section>
    <dl className="rm-dashboard-metrics" aria-label="Метрики за выбранный период">
      {metrics.map(({ label, value, caption }, index) => <div className="rm-panel rm-dashboard-metric" data-featured={index === 0} key={label}>
        <dt>{label}</dt><dd><strong>{pending ? '—' : number.format(value)}</strong><span className="rm-meta">{caption}</span></dd>
      </div>)}
    </dl>
    <dl className="rm-analytics-strip" aria-label="Охват и качество данных">
      <div><dt>Компаний в событиях<small>По уникальным ИНН</small></dt><dd>{pending ? '—' : number.format(analytics.companies)}</dd></div>
      <div><dt>Компания установлена<small>{pending ? 'Загружаем данные' : `${number.format(analytics.verified)} из ${number.format(events.length)} событий`}</small></dt><dd>{pending || analytics.verifiedShare === null ? '—' : percent.format(analytics.verifiedShare)}</dd></div>
      <div><dt>Срочных в очереди<small>Рекомендации без статуса работы</small></dt><dd>{pending ? '—' : number.format(analytics.urgent)}</dd></div>
    </dl>
    <div className="rm-dashboard-charts">
      <section className="rm-panel rm-dashboard-panel">
        <header className="rm-dashboard-section-head"><div><h2>Динамика событий</h2><p className="rm-meta">Количество публикаций за период</p></div><span className="rm-chart-total">{pending ? '—' : number.format(events.length)} <small>событий</small></span></header>
        {!pending && <ul className="rm-dashboard-bars">
          {buckets.map(bucket => <li key={bucket.start}>
            <strong>{bucket.count}</strong>
            <span className="rm-dashboard-bar-track" aria-hidden="true"><span data-peak={bucket.count > 0 && bucket.count === max} style={{ height: `${bucket.count / max * 100}%` }} /></span>
            <span className="rm-meta">{bucket.label}</span>
          </li>)}
        </ul>}
      </section>
      <section className="rm-panel rm-dashboard-panel">
        <header className="rm-dashboard-section-head"><div><h2>Частые триггеры</h2><p className="rm-meta">Пять наиболее частых сигналов</p></div><span className="rm-section-index">01 — 05</span></header>
        {!pending && (top.length ? <ol className="rm-dashboard-top">
          {top.map(([id, count]) => <li key={id}>
            <Badge>{id}</Badge><span className="rm-trigger-ranking"><span>{catalogById.get(id)?.name ?? events.find(event => triggerId(event) === id)?.action?.rule.name ?? 'Наблюдения'}</span><span className="rm-ranking-track" aria-hidden="true"><span style={{ width: `${count / (top[0]?.[1] || 1) * 100}%` }} /></span></span>
            <strong>{number.format(count)}</strong>
          </li>)}
        </ol> : <p className="rm-meta">За этот период нет событий с указанным триггером.</p>)}
      </section>
    </div>
    <div className="rm-dashboard-charts rm-dashboard-work">
      <section className="rm-panel rm-dashboard-panel" aria-labelledby="recommendations-title">
        <header className="rm-dashboard-section-head"><div><h2 id="recommendations-title">Структура рекомендаций</h2><p className="rm-meta">Что можно обсудить и проверить</p></div></header>
        {pending ? <p className="rm-meta">Загружаем рекомендации…</p> : <>
          <ul className="rm-action-breakdown">{analytics.breakdown.map(item => <li key={item.kind} data-kind={item.kind}>
            <span className="rm-breakdown-label"><i aria-hidden="true" />{item.label}</span><strong>{number.format(item.count)}</strong>
            <span className="rm-breakdown-track" aria-hidden="true"><span style={{ width: `${item.count / Math.max(1, analytics.recommendationCount) * 100}%` }} /></span>
          </li>)}</ul>
          {!analytics.recommendationCount && <p className="rm-meta">За этот период рекомендаций нет.</p>}
        </>}
        <div className="rm-work-progress"><h3>Работа с событиями</h3>
          <div className="rm-work-progress-track" aria-hidden="true">
            <span data-status="completed" style={{ width: `${analytics.completed / Math.max(1, events.length) * 100}%` }} />
            <span data-status="active" style={{ width: `${analytics.active / Math.max(1, events.length) * 100}%` }} />
          </div>
          <ul className="rm-work-legend"><li data-status="new">Без статуса <strong>{pending ? '—' : number.format(analytics.newEvents)}</strong></li><li data-status="active">В работе <strong>{pending ? '—' : number.format(analytics.active)}</strong></li><li data-status="completed">Завершено <strong>{pending ? '—' : number.format(analytics.completed)}</strong></li></ul>
          <p className="rm-meta">Статусы работы сохранены в этом браузере.</p>
        </div>
      </section>
      <section className="rm-panel rm-dashboard-panel" aria-labelledby="queue-title">
        <header className="rm-dashboard-section-head"><div><h2 id="queue-title">Требуют внимания</h2><p className="rm-meta">Сначала срочные и важные рекомендации</p></div><span className="rm-count">{pending ? '—' : number.format(analytics.queue.length)}</span></header>
        {pending ? <p className="rm-meta">Загружаем события…</p> : analytics.queue.length ? <ol className="rm-attention-list">
          {analytics.queue.slice(0, 4).map(event => <li key={event.id}><a href={radarLink('events', event.id)}>
            <div className="rm-attention-meta"><Badge tone={event.action?.kind === 'risk' ? 'risk' : event.action?.urgent ? 'warm' : undefined}>{event.action && actionKindLabels[event.action.kind]}</Badge><time dateTime={activityDate(event)}>{shortDate.format(new Date(activityDate(event)))}</time></div>
            <strong>{event.subject}</strong><span>{event.action && actionHeading(event.action)}</span><span className="rm-attention-arrow" aria-hidden="true">↗</span>
          </a></li>)}
        </ol> : <div className="rm-dashboard-empty"><span aria-hidden="true">✓</span><h3>Очередь свободна</h3><p className="rm-meta">{events.length ? 'Все рекомендации за период уже взяты в работу или завершены.' : 'Выберите период с событиями, чтобы увидеть рекомендации.'}</p></div>}
      </section>
    </div>
    <TriggerGraph events={all.events} pending={all.pending} failed={all.failed} />
    <p className="rm-meta rm-dashboard-status">Период с {formatDay(since)} по {formatDay(range?.to ?? today)}</p>
  </section>
}
