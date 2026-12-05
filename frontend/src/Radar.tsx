import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { DateRangePicker, rangeLabel } from './DateRangePicker'
import type { DateRange } from './DateRangePicker'
import { sourceUrl } from './api'
import {
  actionFor, activityDate, dayAfter, dayKey, eventLabels, formatDay, formatStamp, laneLabels,
  periodStart, radarLink, radarStream,
} from './radarData'
import type { DataMode, EventCard, ManagerAction, Stream } from './radarData'
import { triggerCatalog } from './triggerCatalog'

export function Badge({ children, tone }: { children: ReactNode; tone?: 'warm' | 'risk' | 'ok' }) {
  return <span className="rm-pill" data-tone={tone}>{children}</span>
}

const byLatest = (first: EventCard, second: EventCard) => Date.parse(activityDate(second)) - Date.parse(activityDate(first))
const eventName = (event: EventCard) => event.synthetic_company_id ? event.title : eventLabels[event.event_type] ?? event.title

type FeedState = {
  items: EventCard[]
  offsets: (number | null)[]
  pending: boolean
  failed: boolean
  total?: number
}

function useFeed(streams: Stream[], live = true) {
  const [state, setState] = useState<FeedState>({ items: [], offsets: [], pending: true, failed: false })
  const request = useRef<AbortController | null>(null)

  const fetchPages = useCallback(async (offsets: (number | null)[], reset: boolean, background = false) => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    if (!background) setState(current => ({
      items: reset ? [] : current.items,
      offsets,
      pending: true,
      failed: false,
      total: reset ? undefined : current.total,
    }))

    const results = await Promise.allSettled(streams.map((stream, index) => {
      const offset = offsets[index]
      return offset == null ? null : stream(offset, controller.signal)
    }))
    if (controller.signal.aborted) return

    setState(current => {
      const byId = new Map((background && !results.some(result => result.status === 'rejected') ? [] : current.items).map(item => [item.id, item]))
      const next = results.map((result, index) => {
        if (result.status === 'rejected') return offsets[index]
        result.value?.items.forEach(item => byId.set(item.id, item))
        return result.value?.next ?? null
      })
      const first = results[0]
      return {
        items: Array.from(byId.values()).sort(byLatest),
        total: first?.status === 'fulfilled' ? first.value?.total : current.total,
        offsets: next,
        pending: false,
        failed: results.some(result => result.status === 'rejected'),
      }
    })
  }, [streams])

  const refresh = useCallback(() => fetchPages(streams.map(() => 0), true), [fetchPages, streams])
  useEffect(() => {
    void refresh()
    const timer = live ? window.setInterval(() => void fetchPages(streams.map(() => 0), false, true), 20_000) : undefined
    return () => { window.clearInterval(timer); request.current?.abort() }
  }, [refresh, fetchPages, streams, live])

  return {
    ...state,
    hasMore: state.offsets.some(offset => offset !== null),
    more: () => fetchPages(state.offsets, false),
    refresh,
  }
}

function FeedFooter({ feed, empty }: { feed: ReturnType<typeof useFeed>; empty?: ReactNode }) {
  return <>
    {feed.pending && <p className="rm-empty" role="status">Загружаем данные…</p>}
    {feed.failed && <div className="rm-empty rm-inline" role="alert">
      <span>{feed.items.length ? 'Часть записей пока недоступна.' : 'Сервис событий сейчас недоступен.'}</span>
      <button type="button" className="rm-secondary" onClick={() => void feed.more()}>Повторить</button>
    </div>}
    {!feed.pending && !feed.failed && empty}
    {!feed.pending && !feed.failed && feed.hasMore && <div className="rm-toolbar rm-load-more">
      <button type="button" className="rm-secondary" onClick={() => void feed.more()}>Загрузить ещё</button>
    </div>}
  </>
}

type Quick = 'all' | 'today' | 'offer' | 'risk'
type Signal = { event: EventCard; action: ManagerAction }
const quickLabels = { today: 'В работу сегодня', offer: 'Предложения', risk: 'Проверить риски' } as const

export function Signals({ work, today, mode }: { work: Set<string>; today: string; mode: DataMode }) {
  const [quick, setQuick] = useState<Quick>('all')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const sourceQuery = mode !== 'real' ? query.trim() : ''
  const streams = useMemo(() => {
    const since = mode === 'mixed' ? undefined : periodStart(121, today)
    return [radarStream('ready', { since }, true, mode, sourceQuery)]
  }, [today, mode, sourceQuery])
  const feed = useFeed(streams, mode !== 'synthetic')
  const signals = feed.items.flatMap<Signal>(event => {
    const action = actionFor(event)
    return action ? [{ event, action }] : []
  }).sort((a, b) => Number(b.action.urgent) - Number(a.action.urgent)
    || Number(b.action.kind === 'risk') - Number(a.action.kind === 'risk')
    || byLatest(a.event, b.event))
  const matchesQuick = ({ event, action }: Signal, value: Quick) => value === 'all'
    || (value === 'today' ? action.urgent && !work.has(event.id) : action.kind === value)
  const term = query.trim().toLocaleLowerCase('ru')
  const visible = signals.filter(signal => matchesQuick(signal, quick)
    && (!term || signal.event.subject.toLocaleLowerCase('ru').includes(term) || signal.event.inn?.includes(term))
    && (!status || (status === 'active') === work.has(signal.event.id)))

  return <section aria-labelledby="signals-title">
    <header className="rm-title rm-signals-head">
      <h1 id="signals-title">Сигналы</h1>
      <time className="rm-meta" dateTime={today}>{formatDay(today)}</time>
    </header>
    <div className="rm-quick" aria-label="Быстрые фильтры">
      {(Object.entries(quickLabels) as [Exclude<Quick, 'all'>, string][]).map(([key, label]) => (
        <button key={key} type="button" data-quick={key} aria-pressed={quick === key}
          onClick={() => setQuick(quick === key ? 'all' : key)}>
          <strong>{feed.pending && feed.items.length === 0 || feed.failed && feed.items.length === 0
            ? '—' : signals.filter(signal => matchesQuick(signal, key)).length}</strong>
          <span>{label}</span>
        </button>
      ))}
    </div>
    <section className="rm-panel" aria-label="Очередь менеджера">
      <div className="rm-toolbar">
        <div className="rm-inline"><h2>Очередь менеджера</h2><span className="rm-count" aria-live="polite">
          {visible.length}{feed.total !== undefined && quick === 'all' && !status ? ` из ${feed.total.toLocaleString('ru-RU')}` : ''}
        </span></div>
        <div className="rm-inline rm-queue-controls">
          <input type="search" value={query} aria-label="Найти компанию" maxLength={80}
            placeholder={mode === 'real' ? 'Компания или ИНН' : 'Компания, ИНН или ID'}
            onChange={event => setQuery(event.target.value)} />
          <span className="rm-status-picker">
            <select value={status} aria-label="Статус работы" onChange={event => setStatus(event.target.value)}>
              <option value="">Любой статус</option><option value="new">Новые</option><option value="active">В работе</option>
            </select>
          </span>
          <button type="button" className="rm-secondary" disabled={feed.pending} onClick={() => void feed.refresh()}>Обновить ленту</button>
        </div>
      </div>
      {visible.length > 0 && <div className="rm-columns rm-grid" aria-hidden="true">
        <span>Компания и событие</span><span>Следующее действие</span><span>Важность и срок</span><span />
      </div>}
      {visible.map(({ event, action }) => (
        <a key={event.id} href={radarLink('signals', event.id, mode)} className="rm-signal rm-grid" data-urgent={action.urgent}>
          <span className="rm-stack"><strong>{event.subject}</strong><span className="rm-meta">{eventName(event)}</span></span>
          <span className="rm-stack"><strong>{action.rule.product}</strong><span className="rm-pills">
            <Badge tone={action.kind === 'risk' ? 'risk' : undefined}>{action.kind === 'risk' ? 'Риск' : 'Продукт'}</Badge>
            {work.has(event.id) && <Badge tone="ok">В работе</Badge>}
          </span></span>
          <span className="rm-stack">
            <span className="rm-meta">{action.importance} важность</span>
            <Badge tone={action.urgent ? 'warm' : undefined}>{action.urgency}</Badge>
          </span><span className="rm-arrow" aria-hidden="true">›</span>
        </a>
      ))}
      <FeedFooter feed={feed} empty={!visible.length && <div className="rm-empty">
        {term || status || quick !== 'all'
          ? 'По выбранным условиям сигналов нет.'
          : <><h3>Подтверждённых сигналов пока нет</h3><p>Записи закупок и события на проверке доступны в <a href={radarLink('events', undefined, mode)}>ленте событий</a>.</p></>}
      </div>} />
    </section>
  </section>
}

const periods = [[1, 'Сегодня'], [7, 'За 7 дней'], [30, 'За 30 дней'], [120, 'За 120 дней']] as const

export function Events({ today, mode }: { today: string; mode: DataMode }) {
  const [days, setDays] = useState<number>(mode === 'mixed' ? 0 : 120)
  const [range, setRange] = useState<DateRange | null>(null)
  const presetStart = days ? periodStart(days, today) : undefined
  const since = range ? periodStart(1, range.from) : presetStart
  const until = range || days ? dayAfter(range?.to ?? today) : undefined
  const streams = useMemo(() => {
    const bounds = { since, until }
    return [radarStream(null, bounds, false, mode)]
  }, [since, until, mode])
  const feed = useFeed(streams, mode !== 'synthetic')
  const groups = new Map<string, EventCard[]>()
  for (const event of feed.items) {
    const date = new Date(activityDate(event))
    const key = Number.isNaN(date.getTime()) ? '' : dayKey(date)
    const group = groups.get(key) ?? []
    group.push(event)
    groups.set(key, group)
  }

  return <section aria-labelledby="events-title">
    <header className="rm-title"><div><h1 id="events-title">Все события</h1><p>По дате публикации или получения записи</p></div></header>
    <div className="rm-toolbar rm-periods">
      <div className="rm-inline" aria-label="Период">
        {(mode === 'mixed' ? [[0, 'За всё время'] as const, ...periods] : periods).map(([value, name]) => <button key={value} type="button" className="rm-secondary" aria-pressed={!range && days === value}
          onClick={() => { setRange(null); setDays(value) }}>{name}</button>)}
        <DateRangePicker value={range} fallback={{ from: dayKey(new Date(presetStart ?? periodStart(120, today))), to: today }} today={today} onApply={setRange} />
      </div>
      <div className="rm-inline">
        {range && <span className="rm-meta">{rangeLabel(range)}</span>}
        <span className="rm-meta" aria-live="polite">Показано {feed.items.length}{feed.total !== undefined ? ` из ${feed.total.toLocaleString('ru-RU')}` : ''}</span>
        <button type="button" className="rm-secondary" disabled={feed.pending} onClick={() => void feed.refresh()}>Обновить ленту</button>
      </div>
    </div>
    <div className="rm-panel">
      {Array.from(groups, ([day, events]) => <section key={day} aria-label={day ? formatDay(day) : 'Без даты'}>
        <h2 className="rm-day">{day ? formatDay(day) : 'Дата отсутствует'}</h2>
        {events.map(event => {
          const action = actionFor(event)
          return <a key={event.id} href={radarLink('events', event.id, mode)} className="rm-event">
            <span className="rm-stack"><strong>{eventName(event)}</strong>
              <span className="rm-meta">{event.subject} · {event.source.name} · {formatStamp(activityDate(event))}</span></span>
            <span className="rm-pills">{action
              ? <Badge tone={action.kind === 'risk' ? 'risk' : undefined}>{action.kind === 'risk' ? 'Риск' : 'Продукт'}</Badge>
              : <Badge tone={event.lane === 'review' ? 'warm' : undefined}>{laneLabels[event.lane]}</Badge>}</span>
            <span className="rm-arrow" aria-hidden="true">›</span>
          </a>
        })}
      </section>)}
      <FeedFooter feed={feed} empty={!feed.items.length && <p className="rm-empty">За этот период событий нет.</p>} />
    </div>
  </section>
}

const categories = new Map<string, typeof triggerCatalog>()
for (const rule of triggerCatalog) {
  const group = categories.get(rule.category) ?? []
  group.push(rule)
  categories.set(rule.category, group)
}

export function Catalog() {
  const [category, setCategory] = useState('Контракты и закупки')

  return <section aria-labelledby="catalog-title">
    <header className="rm-title"><div><h1 id="catalog-title">Каталог триггеров</h1>
      <p>Промышленная робототехника, автоматизация и приборостроение</p>
      <p>{triggerCatalog.length} правил в {categories.size} категориях</p></div></header>
    <div className="rm-catalog">
      <section className="rm-panel" aria-label="Категории триггеров">
        <div className="rm-section-title"><h2>Категории</h2></div>
        {Array.from(categories, ([name, rules]) => <button key={name} type="button" className="rm-cat"
          aria-pressed={name === category} onClick={() => setCategory(name)}><span>{name}</span><Badge>{rules.length}</Badge></button>)}
      </section>
      <section className="rm-panel" aria-label="Правила выбранной категории">
        <div className="rm-section-title"><h2>{category}</h2></div>
        <div className="rm-section-body">
          {categories.get(category)?.map(rule => <details className="rm-rule" key={rule.id}>
            <summary><Badge>{rule.id}</Badge> {rule.name}</summary>
            <p>{rule.product}</p><p className="rm-meta">{rule.condition}</p>
            <dl className="rm-rule-details">
              <dt>Подсегмент</dt><dd>{rule.segment}</dd>
              <dt>Направление</dt><dd>{rule.direction} · {rule.sign.toLocaleLowerCase('ru')} сигнал</dd>
              <dt>Горизонт</dt><dd>{rule.horizon}</dd>
              <dt>Что проверять</dt><dd>{rule.measure}</dd>
              <dt>Формула или правило</dt><dd>{rule.formula}</dd>
              <dt>Источник</dt><dd>{rule.origin}</dd>
              <dt>Ссылки и места проверки</dt>
              <dd className="rm-rule-references">
                {rule.reference.split('\n').map((reference, index) => {
                  const href = sourceUrl(reference)
                  return <div key={index}>{href
                    ? <a href={href} target="_blank" rel="noopener noreferrer">{reference}</a>
                    : reference}</div>
                })}
              </dd>
              <dt>Доступность данных</dt><dd>{rule.availability}</dd>
              <dt>Автоматизация</dt><dd>{rule.automation}</dd>
              <dt>Перед выводом</dt><dd>{rule.checks}</dd>
            </dl>
          </details>)}
        </div>
      </section>
    </div>
  </section>
}
