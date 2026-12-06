import { marketPublications } from './marketPublications'
import { api } from './api'

export type Lane = 'ready' | 'review' | 'market'
export type Proof = {
  quote: string
  url?: string | null
  release_url?: string
  locator?: { xml_file: string; record_id: string }
}
type Fact = { label: string; value: string | number }
type Company = {
  inn?: string
  name: string
  category?: string | null
  okved_main?: string | null
  source?: { url: string; xml_file: string; record_id: string }
}
type CompanyCheck = {
  enabled?: boolean
  status: 'idle' | 'queued' | 'running' | 'ready' | 'partial' | 'error'
  checked_at?: string | null
  report?: {
    sources?: { name: string; status: string; found: number }[]
    model?: 'used' | 'disabled' | 'limited' | 'unavailable' | 'no_text'
    findings?: number
    message?: string
  }
}
export type EventCard = {
  id: string
  title?: string
  lane: Lane
  action?: ManagerAction | null
  initial_sample?: boolean
  trigger_id?: string | null
  event_type: string
  subject: string
  inn: string | null
  description: string
  modality: string
  period: string | null
  observed_at: string
  source: {
    name: string
    url: string | null
    release_url?: string
    record_url?: string
    published_at: string | null
    published_at_precision?: string | null
    source_as_of?: string | null
  }
  display_facts: Fact[]
  review_reasons: string[]
  identity: {
    status?: string
    company?: Company | null
    evidence: Proof[]
    candidates?: { inn: string; name: string; region: string }[]
  }
  evidence?: Proof[]
  company_check?: CompanyCheck
  company_history?: { id: string; title: string; type: string; stage: string; date: string;
    occurred?: string | null; url: string; source: string; excerpt?: string | null; role?: string | null;
    description?: string; facts?: Fact[] }[]
  context?: { title: string; date: string | null; value?: string; currency?: string; url: string }[]
}
export const laneLabels: Record<Lane, string> = {
  ready: 'Компания установлена',
  review: 'На проверке',
  market: 'Рынок и программы',
}

export const eventLabels: Record<string, string> = {
  investment_plan: 'Проект расширения прошёл экспертизу',
  expansion: 'Запуск производственных мощностей',
  product_registry: 'Сообщение о включении продукции в ГИСП',
  support_observed: 'Опубликована запись о господдержке',
  grant_support: 'Опубликована финансовая поддержка',
  deployment: 'Внедрение роботизированного решения',
  product_announcement: 'Анонс робототехнической продукции',
  support_awarded: 'Результат отбора или финансирование',
  support_candidate: 'Возможная применимость программы',
  tax_debt_change: 'Изменилась задолженность по срезам',
  court_review: 'Сообщение о суде',
  bankruptcy_review: 'Сообщение о банкротстве',
  telegram_news_review: 'Публикация Telegram',
  contract_signed: 'Подписан контракт',
  contract_cancelled: 'Расторгнут контракт',
  tender_awarded: 'Компания выиграла закупку',
  procurement_notice: 'Опубликовано извещение о закупке',
  procurement_contract: 'Карточка контракта',
  vacancy_observed: 'Опубликована вакансия',
  business_activity_notice: 'Подано уведомление о начале деятельности',
  tax_debt: 'Налоговая задолженность',
  tax_debt_appeared: 'Долг появился в публикации ФНС',
  business_expansion: 'Расширение бизнеса',
  funding_raised: 'Привлечено финансирование',
  support_program: 'Программа поддержки',
  industry_change: 'Изменение рынка',
  business_closure: 'Закрытие объектов',
  other_business_event: 'Событие компании',
  grant_awarded: 'Присуждён грант',
  sales_channel: 'Новый канал сбыта',
  foreign_trade: 'Внешняя торговля',
  court_claim: 'Судебное дело',
  company_registered: 'Регистрация компании',
  hiring_growth: 'Рост найма',
  capital_change: 'Изменение капитала или структуры',
  enforcement: 'Взыскание',
  insolvency: 'Сведения о банкротстве',
}

const timeZone = 'Europe/Moscow'
const dayKeyFormatter = new Intl.DateTimeFormat('sv-SE', { timeZone, dateStyle: 'short' })
const dayFormatter = new Intl.DateTimeFormat('ru-RU', { timeZone, day: 'numeric', month: 'long', year: 'numeric' })
const stampFormatter = new Intl.DateTimeFormat('ru-RU', { timeZone, day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })

export function dayKey(value = new Date()): string {
  return dayKeyFormatter.format(value)
}

export function formatDay(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : dayFormatter.format(date)
}

export function formatStamp(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : stampFormatter.format(date)
}

export function periodStart(days: number, today = dayKey()): string {
  const date = new Date(`${today}T00:00:00+03:00`)
  date.setUTCDate(date.getUTCDate() - days + 1)
  return date.toISOString()
}

export function dayAfter(day: string): string {
  const date = new Date(`${day}T00:00:00+03:00`)
  date.setUTCDate(date.getUTCDate() + 1)
  return date.toISOString()
}

export function activityDate(event: EventCard): string {
  return event.source.published_at ?? event.observed_at
}

export function eventName(event: EventCard) {
  return event.title || eventLabels[event.event_type] || 'Событие компании'
}

export const isNews = (event: EventCard) => event.event_type === 'telegram_news_review'
export const newsTopic = (event: EventCard) => event.display_facts.find(fact => fact.label === 'Тема')?.value

export type Page = { items: EventCard[]; next: number | null; total?: number }
type ApiPage<T> = { items: T[]; total: number }
export type Stream = (offset: number, signal: AbortSignal) => Promise<Page>
type EventWindow = { since?: string; until?: string }
const pageSize = 30

function windowedStream(window: EventWindow, load: (offset: number, signal: AbortSignal) => Promise<ApiPage<EventCard>>): Stream {
  const since = window.since ? Date.parse(window.since) : -Infinity
  const until = window.until ? Date.parse(window.until) : Infinity

  return async (start, signal) => {
    let offset = start
    for (;;) {
      const { items, total } = await load(offset, signal)
      const matching = items.filter(event => {
        const time = Date.parse(activityDate(event))
        return since <= time && time < until
      })
      const reachedStart = items.some(event => Date.parse(activityDate(event)) < since)
      const next = offset + pageSize
      if (reachedStart || next >= total) return { items: matching, next: null }
      if (matching.length) return { items: matching, next }
      // The APIs sort newest first and do not accept an upper date bound.
      offset = next
    }
  }
}

export function radarLink(section: string, id?: string) {
  return `#${section}${id ? '/' + encodeURIComponent(id) : ''}`
}

export function newsLink(id?: string, inn?: string | null) {
  return radarLink('news', id) + (inn ? `?inn=${encodeURIComponent(inn)}` : '')
}

export function radarStream(window: EventWindow, signals = false): Stream {
  return windowedStream(window, (offset, signal) => {
    const params = new URLSearchParams({ offset: String(offset), limit: String(pageSize), exclude_news: 'true' })
    if (signals) params.set('signals', 'true')
    return api<ApiPage<EventCard>>(`/api/v1/radar/events?${params}`, { signal })
  })
}

export type NewsFilters = { inn?: string; scope?: 'company' | 'market' | ''; query?: string }

export async function loadNews(filters: NewsFilters, offset: number, limit: number, signal: AbortSignal): Promise<Page> {
  const params = new URLSearchParams({ offset: String(offset), limit: String(limit) })
  if (filters.inn) params.set('inn', filters.inn)
  if (filters.scope) params.set('scope', filters.scope)
  if (filters.query) params.set('query', filters.query)
  const { items, total } = await api<ApiPage<EventCard>>(`/api/v1/radar/news?${params}`, { signal })
  return { items, total, next: offset + limit < total ? offset + limit : null }
}

export async function loadEvent(id: string, signal: AbortSignal): Promise<EventCard> {
  const publication = marketPublications.find(event => event.id === id)
  if (!publication) return api<EventCard>(`/api/v1/radar/events/${encodeURIComponent(id)}`, { signal })
  if (!publication.inn) return publication
  try {
    const { items } = await api<{ items: NonNullable<EventCard['company_history']> }>(
      `/api/v1/radar/companies/${encodeURIComponent(publication.inn)}/history`, { signal })
    const source = publication.source.url?.replace(/\/$/, '')
    return { ...publication, company_history: items.filter(item => item.url.replace(/\/$/, '') !== source) }
  } catch (error) {
    if (signal.aborted) throw error
    return publication
  }
}

export type Recommendation = { id: string; name: string; url: string; priority: number; reason: string; check: string; condition?: string }
export const actionKindLabels = { risk: 'Риск', offer: 'Продукт', hypothesis: 'Гипотеза', clarify: 'Уточнение' } as const
export type ManagerAction = {
  rule: { id: string; name: string; product: string; checks: string }
  headline?: string
  kind: keyof typeof actionKindLabels; importance: 'Высокая' | 'Средняя'; urgency: string; urgent: boolean
  next: string; why: string; products: Recommendation[]
  context_evidence?: { url: string; source: string }
}

export const actionFor = (event: EventCard) => event.action ?? null
export const actionHeading = (action: ManagerAction) => action.headline || action.rule.product
