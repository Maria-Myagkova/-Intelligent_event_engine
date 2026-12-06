import { marketPublications } from './marketPublications'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { DateRangePicker } from './DateRangePicker'
import type { DateRange, PeriodDays } from './DateRangePicker'
import { sourceUrl } from './api'
import {
  actionFor, actionHeading, actionKindLabels, activityDate, dayAfter, dayKey, eventName, formatDay, formatStamp, laneLabels,
  loadNews, newsLink, newsTopic, periodStart, radarLink, radarStream,
} from './radarData'
import type { EventCard, ManagerAction, NewsFilters, Stream } from './radarData'
import type { EventWork } from './eventWork'
import { triggerCatalog } from './triggerCatalog'

export function Badge({ children, tone }: { children: ReactNode; tone?: 'warm' | 'risk' | 'ok' | 'neutral' }) {
  return <span className="rm-pill" data-tone={tone}>{children}</span>
}

function EntryLink({ id, onOpen, urgent, section = 'events', href = radarLink(section, id), children }: {
  id: string
  onOpen: (id: string) => void
  urgent?: boolean
  section?: 'events' | 'history' | 'news'
  href?: string
  children: ReactNode
}) {
  return <a href={href} className={`rm-event ${section === 'events' ? 'rm-grid' : section === 'news' ? 'rm-news-entry' : 'rm-history-entry'}`}
    data-urgent={urgent} aria-haspopup="dialog" onClick={event => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      event.preventDefault()
      event.currentTarget.focus({ preventScroll: true })
      onOpen(id)
    }}>
    {children}<span className="rm-arrow" aria-hidden="true">›</span>
  </a>
}

const byLatest = (first: EventCard, second: EventCard) => Date.parse(activityDate(second)) - Date.parse(activityDate(first))
function prioritizedStream(stream: Stream): Stream {
  return async (start, signal) => {
    const items: EventCard[] = []
    let offset: number | null = start
    // Load every rated event in the selected window before showing lower-priority records.
    while (offset !== null) {
      const page = await stream(offset, signal)
      items.push(...page.items)
      offset = page.next
    }
    return { items, next: null }
  }
}

type FeedState = {
  items: EventCard[]
  offsets: (number | null)[]
  pending: boolean
  failed: boolean
}

function useFeed(streams: Stream[]) {
  const [state, setState] = useState<FeedState>({ items: [], offsets: [], pending: true, failed: false })
  const request = useRef<AbortController | null>(null)

  const fetchPages = useCallback(async (offsets: (number | null)[], reset: boolean) => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setState(current => ({
      items: reset ? [] : current.items,
      offsets,
      pending: true,
      failed: false,
    }))

    const results = await Promise.allSettled(streams.map((stream, index) => {
      const offset = offsets[index]
      return offset == null ? null : stream(offset, controller.signal)
    }))
    if (controller.signal.aborted) return

    setState(current => {
      const byId = new Map(current.items.map(item => [item.id, item]))
      const next = results.map((result, index) => {
        if (result.status === 'rejected') return offsets[index]
        result.value?.items.forEach(item => byId.set(item.id, item))
        return result.value?.next ?? null
      })
      return {
        items: Array.from(byId.values()).sort(byLatest),
        offsets: next,
        pending: false,
        failed: results.some(result => result.status === 'rejected'),
      }
    })
  }, [streams])

  const refresh = useCallback(() => fetchPages(streams.map(() => 0), true), [fetchPages, streams])
  useEffect(() => {
    void refresh()
    return () => request.current?.abort()
  }, [refresh])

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

const importanceOrder = { 'Высокая': 0, 'Средняя': 1, 'Без оценки': 2 } as const
const defaultDays: PeriodDays = 0

type FeedFilters = {
  query: string
  days: PeriodDays
  range: DateRange | null
  importance: keyof typeof importanceOrder | ''
  kind: ManagerAction['kind'] | 'none' | ''
  status: 'new' | 'active' | ''
  sort: 'importance' | 'latest'
}

const defaultFilters: FeedFilters = { query: '', days: defaultDays, range: null, importance: '', kind: '', status: '', sort: 'importance' }

function FeedSelect({ label, value, onChange, children }: {
  label: string
  value: string
  onChange: (value: string) => void
  children: ReactNode
}) {
  return <label className="rm-filter-field">
    <span>{label}</span>
    <span className="rm-status-picker">
      <select value={value} onChange={event => onChange(event.target.value)}>{children}</select>
    </span>
  </label>
}

export function Events({ work, today, onOpen }: {
  work: ReadonlyMap<string, EventWork>; today: string; onOpen: (id: string) => void
}) {
  const [filters, setFilters] = useState(defaultFilters)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const { query, days, range, importance, kind, status, sort } = filters
  const term = query.trim().toLocaleLowerCase('ru')
  const presetStart = periodStart(days || 30, today)
  const since = range ? periodStart(1, range.from) : days ? presetStart : undefined
  const until = range || days ? dayAfter(range?.to ?? today) : undefined
  const rankedOnly = importance === 'Высокая' || importance === 'Средняя' || (kind !== '' && kind !== 'none')
  const streams = useMemo(() => {
    const bounds = { since, until }
    if (rankedOnly) return [prioritizedStream(radarStream(bounds, true))]
    const stream = radarStream(bounds)
    const publications: Stream = async () => ({
      items: marketPublications.filter(event => {
        const date = Date.parse(activityDate(event))
        return (!since || date >= Date.parse(since)) && (!until || date < Date.parse(until))
      }),
      next: null,
    })
    return sort === 'importance'
      ? [stream, prioritizedStream(radarStream(bounds, true)), publications]
      : [stream, publications]
  }, [since, until, rankedOnly, sort])
  const feed = useFeed(streams)
  const visible = feed.items.map(event => {
    const action = actionFor(event)
    return { event, action, importance: action?.importance ?? 'Без оценки' as const }
  }).filter(item => {
    const { event, action } = item
    const matchesQuery = !term || event.subject.toLocaleLowerCase('ru').includes(term) || event.inn?.includes(term)
    const workStatus = work.get(event.id)?.status ?? 'new'
    return workStatus !== 'completed' && matchesQuery && (!status || status === workStatus)
      && (!importance || item.importance === importance)
      && (!kind || (action?.kind ?? 'none') === kind)
  }).sort((a, b) => (sort === 'importance' ? importanceOrder[a.importance] - importanceOrder[b.importance] : 0)
    || byLatest(a.event, b.event))
  const canLoadMatches = feed.hasMore
  const filtered = Boolean(term || importance || kind || status)
  const customized = filtered || range !== null || days !== defaultDays || sort !== defaultFilters.sort

  return <section aria-labelledby="events-title">
    <header className="rm-title">
      <div><h1 id="events-title" tabIndex={-1}>Лента событий</h1><p>События компаний, рекомендации и риски</p></div>
    </header>
    <div className="rm-panel">
      <div className="rm-feed-head">
        <button type="button" className="rm-secondary rm-feed-filter-toggle" aria-expanded={filtersOpen}
          aria-controls="feed-controls" onClick={() => setFiltersOpen(open => !open)}>
          {filtersOpen ? 'Свернуть фильтры' : customized ? 'Фильтры применены' : 'Фильтры'}
          <span className="rm-catalog-chevron" aria-hidden="true" />
        </button>
        <div className="rm-feed-controls" id="feed-controls" data-open={filtersOpen}>
          <div className="rm-feed-filters" role="group" aria-label="Фильтры ленты">
            <label className="rm-filter-field rm-feed-search">
              <span>Компания или ИНН</span>
              <input type="search" value={query} placeholder="Поиск по ленте"
                onChange={event => setFilters({ ...filters, query: event.target.value })} />
            </label>
            <div className="rm-filter-field">
              <span id="feed-period-label">Период</span>
              <DateRangePicker value={range} days={days} fallback={{ from: dayKey(new Date(presetStart)), to: today }} today={today}
                onApply={range => setFilters({ ...filters, range })}
                onPreset={days => setFilters({ ...filters, days, range: null })} />
            </div>
            <FeedSelect label="Важность" value={importance} onChange={value => setFilters({ ...filters, importance: value as FeedFilters['importance'] })}>
              <option value="">Любая</option>
              {Object.keys(importanceOrder).map(label => <option key={label} value={label}>{label}</option>)}
            </FeedSelect>
            <FeedSelect label="Рекомендация" value={kind} onChange={value => setFilters({ ...filters, kind: value as FeedFilters['kind'] })}>
              <option value="">Все события</option><option value="offer">Предложения</option>
              <option value="hypothesis">Продуктовые гипотезы</option>
              <option value="risk">Риски</option><option value="clarify">Уточнения</option>
              <option value="none">Без действия</option>
            </FeedSelect>
            <FeedSelect label="Статус работы" value={status} onChange={value => setFilters({ ...filters, status: value as FeedFilters['status'] })}>
              <option value="">Любой</option><option value="new">Новые</option><option value="active">В работе</option>
            </FeedSelect>
            <FeedSelect label="Сортировка" value={sort} onChange={value => setFilters({ ...filters, sort: value as FeedFilters['sort'] })}>
              <option value="importance">По важности</option><option value="latest">По свежести</option>
            </FeedSelect>
          </div>
          <div className="rm-feed-toolbar">
            <span className="rm-count" aria-live="polite">Показано {visible.length}</span>
            <div className="rm-inline">
              {customized && <button className="rm-text-button" type="button" onClick={() => setFilters(defaultFilters)}>Сбросить фильтры</button>}
              <button className="rm-text-button" type="button" disabled={feed.pending} onClick={() => void feed.refresh()}>Обновить</button>
            </div>
          </div>
        </div>
        {visible.length > 0 && <div className="rm-columns rm-grid" aria-hidden="true">
          <span>Компания и событие</span><span>Рекомендация</span><span>Важность и срок</span><span />
        </div>}
      </div>
      {visible.map(({ event, action, importance }) => (
        <EntryLink key={event.id} id={event.id} onOpen={onOpen} urgent={action?.urgent}>
          <span className="rm-stack rm-event-subject">
            <strong>{event.subject}</strong>
            <span className="rm-event-name">{eventName(event)}</span>
            <span className="rm-meta">{event.source.name} · <time dateTime={activityDate(event)}>{event.source.published_at_precision === 'day' ? formatDay(activityDate(event)) : formatStamp(activityDate(event))}</time></span>
          </span>
          <span className="rm-stack rm-event-action">
            {action ? <>
              <strong>{actionHeading(action)}</strong>
              <span className="rm-pills">
                <Badge tone={action.kind === 'risk' ? 'risk' : undefined}>{actionKindLabels[action.kind]}</Badge>
              </span>
            </> : <span className="rm-meta">{laneLabels[event.lane]}</span>}
            {work.get(event.id)?.status === 'active' && <Badge tone="ok">В работе</Badge>}
          </span>
          <span className="rm-stack rm-event-priority">
            <Badge tone={importance === 'Высокая' ? 'warm' : importance === 'Без оценки' ? 'neutral' : undefined}>
              {importance === 'Без оценки' ? importance : `${importance} важность`}
            </Badge>
            {action && <span className="rm-meta">{action.urgency}</span>}
          </span>
        </EntryLink>
      ))}
      <FeedFooter feed={{ ...feed, hasMore: canLoadMatches }} empty={!visible.length && <p className="rm-empty">
        {canLoadMatches ? 'В загруженных записях совпадений пока нет.' : filtered
          ? 'По выбранным условиям событий нет.' : 'За этот период событий нет.'}
      </p>} />
    </div>
  </section>
}

export function News({ inn, onOpen }: { inn?: string; onOpen: (id: string) => void }) {
  const [scope, setScope] = useState<NewsFilters['scope']>('')
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const streams = useMemo<Stream[]>(() => [
    (offset, signal) => loadNews({ inn, scope: inn ? undefined : scope, query }, offset, 16, signal),
  ], [inn, scope, query])
  const feed = useFeed(streams)
  const company = inn && feed.items[0]?.subject

  return <section aria-labelledby="news-title">
    <header className="rm-title">
      <div>
        <h1 id="news-title" tabIndex={-1}>Новости</h1>
        <p>{inn ? company || `ИНН ${inn}` : 'Робототехника и автоматизация'}</p>
      </div>
      {inn && <a className="rm-secondary" href={newsLink()}>Все новости</a>}
    </header>
    <div className="rm-panel">
      <form className="rm-news-controls" onSubmit={event => {
        event.preventDefault()
        setQuery(search.trim())
      }}>
        <label className="rm-filter-field rm-news-search">
          <span>Поиск по новостям</span>
          <input type="search" value={search} maxLength={100} placeholder="Заголовок, тема, компания или канал"
            onChange={event => {
              setSearch(event.target.value)
              if (!event.target.value) setQuery('')
            }} />
        </label>
        <button type="submit" className="rm-secondary">Найти</button>
        {!inn && <FeedSelect label="Публикации" value={scope ?? ''} onChange={value => setScope(value as NewsFilters['scope'])}>
          <option value="">Все</option>
          <option value="company">О компаниях</option>
          <option value="market">Об отрасли</option>
        </FeedSelect>}
      </form>
      {feed.items.map(event => (
        <EntryLink key={event.id} id={event.id} onOpen={onOpen} section="news" href={newsLink(event.id, inn)}>
          <span className="rm-stack">
            <strong>{eventName(event)}</strong>
            <span className="rm-meta">{event.source.name} · <time dateTime={activityDate(event)}>{formatDay(activityDate(event))}</time></span>
            <span className="rm-pills">
              {event.inn && <Badge>{event.subject}</Badge>}
              {newsTopic(event) && <Badge tone="neutral">{newsTopic(event)}</Badge>}
            </span>
          </span>
        </EntryLink>
      ))}
      <FeedFooter feed={feed} empty={!feed.items.length && <p className="rm-empty">По выбранным условиям публикаций нет.</p>} />
    </div>
  </section>
}

export function History({ work, onOpen }: { work: ReadonlyMap<string, EventWork>; onOpen: (id: string) => void }) {
  const records = Array.from(work).flatMap(([id, item]) => item.status === 'completed' && !/^(?:sample:|synthetic:)/i.test(id) ? [{ id, ...item }] : [])
    .sort((a, b) => Date.parse(b.completedAt) - Date.parse(a.completedAt))

  return <section aria-labelledby="history-title">
    <header className="rm-title"><div>
      <h1 id="history-title" tabIndex={-1}>История</h1>
      <p>Завершённые события и итоги работы</p>
    </div></header>
    <div className="rm-panel">
      {records.length ? records.map(record => (
        <EntryLink key={record.id} id={record.id} section="history" onOpen={onOpen}>
          <span className="rm-stack rm-history-company">
            <strong>{record.subject}</strong>
            <span className="rm-event-name">{record.title}</span>
            <time className="rm-meta" dateTime={record.completedAt}>{formatStamp(record.completedAt)}</time>
          </span>
          <span className="rm-stack rm-history-outcome">
            <span className="rm-meta">Итог работы</span>
            <span>{record.comment}</span>
          </span>
        </EntryLink>
      )) : <div className="rm-empty">
        <h3>Завершённых событий пока нет</h3>
        <p>Откройте карточку события, чтобы завершить работу и записать итог.</p>
        <a href={radarLink('events', undefined)}>Перейти к ленте</a>
      </div>}
    </div>
  </section>
}

const categories = new Map<string, typeof triggerCatalog>()
for (const rule of triggerCatalog) {
  const group = categories.get(rule.category) ?? []
  group.push(rule)
  categories.set(rule.category, group)
}

const categoryIcons: Record<string, string> = {
  'Налоговые': 'M6 3h12v18l-3-2-3 2-3-2-3 2V3Z M9 8h6 M9 12h6 M9 16h3',
  'Судебные': 'M12 3v17 M8 21h8 M4 7h16 M4 7l-3 6h6L4 7Z M20 7l-3 6h6l-3-6Z',
  'Взыскания и банкротство': 'M12 3 2 20h20L12 3Z M12 9v5 M12 17h.01',
  'Финансовые': 'M4 4v16h16 M7 14l4-4 3 2 5-6 M15 6h4v4',
  'Корпоративные и регистрационные': 'M3 21h18 M5 21V5h9v16 M14 10h5v11 M8 9h3 M8 13h3 M8 17h3',
  'Контракты и закупки': 'M6 3h9l3 3v15H6V3Z M14 3v4h4 M9 12h6 M9 16h6',
  'Продукт и технология': 'M8 8h8v8H8z M5 5h14v14H5z M9 5V2 M15 5V2 M9 22v-3 M15 22v-3 M5 9H2 M5 15H2 M22 9h-3 M22 15h-3',
  'Площадки и цепочки поставок': 'M3 7l9-4 9 4v10l-9 4-9-4V7Z M3 7l9 4 9-4 M12 11v10 M7.5 5l9 4',
  'Кадровые': 'M15 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M5 20a7 7 0 1 1 14 0 M18 13a4 4 0 0 1 4 4 M6 13a4 4 0 0 0-4 4',
  'Отраслевые и внешнеэкономические': 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z M2 12h20 M12 2c5 5 5 15 0 20-5-5-5-15 0-20Z',
}
const pluralRules = new Intl.PluralRules('ru')
const triggerNouns = { one: 'триггер', few: 'триггера', many: 'триггеров', other: 'триггеров' }

function CatalogGroup({ rules }: { rules: typeof triggerCatalog }) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'manual'>('idle')
  const link = new URL(radarLink('catalog', rules[0].id), window.location.href).href

  async function copyGroupLink() {
    try {
      await navigator.clipboard.writeText(link)
      setCopyState('copied')
    } catch {
      setCopyState('manual')
    }
  }

  return <>
    <div className="rm-catalog-share">
      <button type="button" className="rm-secondary" onClick={() => void copyGroupLink()}>Скопировать ссылку на группу</button>
      {copyState === 'copied' && <span className="rm-meta" role="status">Ссылка скопирована</span>}
      {copyState === 'manual' && <input aria-label="Ссылка на группу" readOnly value={link}
        ref={field => { field?.focus(); field?.select() }} />}
    </div>
    <div className="rm-section-body">
      {rules.map(rule => <details className="rm-rule" key={rule.id}>
        <summary><Badge>{rule.id}</Badge><span>{rule.name}</span><span className="rm-catalog-chevron" aria-hidden="true" /></summary>
        <dl className="rm-rule-body">
          <div className="rm-fact rm-rule-wide rm-rule-recommendation">
            <dt>Рекомендация</dt><dd>{rule.product}</dd>
          </div>
          <div className="rm-fact" data-metric="true">
            <dt>Горизонт</dt><dd>{rule.horizon}</dd>
          </div>
          <div className="rm-fact">
            <dt>Направление</dt><dd>{rule.direction} · {rule.sign.toLocaleLowerCase('ru')} сигнал</dd>
            <dt>Подсегмент</dt><dd>{rule.segment}</dd>
          </div>
          <div className="rm-fact"><dt>Когда срабатывает</dt><dd>{rule.condition}</dd></div>
          <div className="rm-fact"><dt>Что проверять</dt><dd>{rule.measure}</dd></div>
          <div className="rm-fact rm-rule-wide"><dt>Формула или правило</dt><dd>{rule.formula}</dd></div>
          <div className="rm-fact rm-rule-wide">
            <dt>Источник</dt><dd><Badge>{rule.origin}</Badge></dd>
            <dt>Ссылки и места проверки</dt>
            <dd className="rm-rule-references">
              {rule.reference.split('\n').map((reference, index) => {
                const href = sourceUrl(reference)
                return <div key={index}>{href
                  ? <a href={href} target="_blank" rel="noopener noreferrer">{reference}</a>
                  : reference}</div>
              })}
            </dd>
          </div>
          <div className="rm-fact"><dt>Доступность данных</dt><dd>{rule.availability}</dd></div>
          <div className="rm-fact"><dt>Автоматизация</dt><dd>{rule.automation}</dd></div>
          <div className="rm-fact rm-rule-wide"><dt>Перед выводом</dt><dd>{rule.checks}</dd></div>
        </dl>
      </details>)}
    </div>
  </>
}

const catalogGroups = Array.from(categories, ([name, rules]) => ({ name, rules, id: rules[0].id }))

export function Catalog({ groupId, onGroupChange }: { groupId?: string; onGroupChange: (id: string) => void }) {
  const rulesTitle = useRef<HTMLHeadingElement>(null)
  const selected = catalogGroups.find(group => group.id === groupId)
    ?? catalogGroups.find(group => group.name === 'Контракты и закупки') ?? catalogGroups[0]

  useEffect(() => {
    if (groupId && window.matchMedia('(max-width: 900px)').matches) {
      rulesTitle.current?.focus({ preventScroll: true })
      rulesTitle.current?.scrollIntoView({ block: 'start' })
    }
  }, [groupId])

  return <section aria-labelledby="catalog-title">
    <header className="rm-title"><div><h1 id="catalog-title">Каталог триггеров</h1>
      <p>{triggerCatalog.length} правил в {categories.size} группах</p></div></header>
    <div className="rm-catalog">
      <section className="rm-panel rm-catalog-groups" aria-labelledby="catalog-groups-title">
        <h2 className="rm-catalog-heading" id="catalog-groups-title" tabIndex={-1}>Группы</h2>
        {catalogGroups.map(({ name, rules, id }) => {
          const countLabel = triggerNouns[pluralRules.select(rules.length) as keyof typeof triggerNouns]
          return <button key={id} type="button" className="rm-cat"
            aria-pressed={selected.id === id} aria-controls="catalog-rules" onClick={() => onGroupChange(id)}>
            <span className="rm-cat-icon" aria-hidden="true">
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
                <path d={categoryIcons[name] ?? 'M4 6h16 M4 12h16 M4 18h16'} />
              </svg>
            </span>
            <span className="rm-stack"><strong>{name}</strong><span className="rm-meta">{rules.length} {countLabel}</span></span>
          </button>
        })}
      </section>
      <section id="catalog-rules" aria-labelledby="catalog-rules-title" className="rm-panel rm-catalog-rules">
        <header className="rm-catalog-heading rm-catalog-rules-heading">
          <h2 id="catalog-rules-title" ref={rulesTitle} tabIndex={-1}>{selected.name}</h2>
          <button type="button" className="rm-text-button rm-catalog-back" onClick={() => {
            document.getElementById('catalog-groups-title')?.focus()
          }}>К группам</button>
        </header>
        <CatalogGroup key={selected.id} rules={selected.rules} />
      </section>
    </div>
  </section>
}
