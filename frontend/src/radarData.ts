import { api } from './api'
import { sampleEvents } from './sampleData'
import { triggerCatalog } from './triggerCatalog'

export type Lane = 'ready' | 'review' | 'market'
export type DataMode = 'real' | 'synthetic' | 'mixed' | 'sample'
export type Proof = {
  quote: string
  url?: string | null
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
export type EventCard = {
  id: string
  title?: string
  lane: Lane
  action?: ManagerAction | null
  initial_sample?: boolean
  synthetic_company_id?: string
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
  tax_debt_decreased: 'Уменьшилась опубликованная задолженность',
  financial_snapshot: 'Опубликованы годовые доходы и расходы',
  headcount_snapshot: 'Опубликована среднесписочная численность',
  tax_offence: 'ФНС опубликовала налоговое правонарушение',
  pilot_completed: 'Завершён промышленный пилот',
  court_review: 'Сообщение о суде',
  bankruptcy_review: 'Сообщение о банкротстве',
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

export function radarLink(section: string, id?: string, mode: DataMode = 'real') {
  return `#${section}${id ? '/' + encodeURIComponent(id) : ''}${mode === 'real' ? '' : '?mode=' + mode}`
}

export function radarStream(lane: Lane | null, window: EventWindow, signals = false, mode: DataMode = 'real', query = ''): Stream {
  async function load(offset: number, signal: AbortSignal) {
    if (mode === 'sample') {
      const term = query.toLocaleLowerCase('ru')
      const items = sampleEvents(dayKey()).filter(event => (!lane || event.lane === lane)
        && (!signals || actionFor(event)) && (event.subject.toLocaleLowerCase('ru').includes(term) || event.inn?.includes(term)))
      return { items: items.slice(offset, offset + pageSize), total: items.length }
    }
    const params = new URLSearchParams({ offset: String(offset), limit: String(pageSize) })
    if (lane) params.set('lane', lane)
    if (signals) params.set('signals', 'true')
    if (mode !== 'real') params.set('mode', mode)
    if (window.since) params.set('since', window.since)
    if (window.until) params.set('until', window.until)
    if (query) params.set('query', query)
    return api<ApiPage<EventCard>>(`/api/v1/radar/events?${params}`, { signal })
  }
  if (mode === 'sample') return windowedStream(window, load)
  return async (offset, signal) => {
    const { items, total } = await load(offset, signal)
    return { items, total, next: offset + pageSize < total ? offset + pageSize : null }
  }
}

export async function loadEvent(id: string, signal: AbortSignal, mode: DataMode): Promise<EventCard> {
  if (id.startsWith('sample:')) {
    const event = sampleEvents(dayKey()).find(event => event.id === id)
    if (!event) throw new Error('Событие не найдено')
    return event
  }
  const lookupMode = id.startsWith('synthetic:') ? mode === 'synthetic' ? mode : 'mixed'
    : mode === 'synthetic' || mode === 'sample' ? 'real' : mode
  const params = lookupMode === 'real' ? '' : `?mode=${lookupMode}`
  return api<EventCard>(`/api/v1/radar/events/${encodeURIComponent(id)}${params}`, { signal })
}

export type Recommendation = { id: string; name: string; url: string; priority: number; reason: string; check: string }
export type ManagerAction = {
  rule: { id: string; name: string; product: string; checks: string }
  kind: 'risk' | 'offer'; importance: 'Высокая' | 'Средняя'; urgency: string; urgent: boolean
  next: string; why: string; products: Recommendation[]
}

const verifiedWinner = /(протокол.{0,160}победител|победител.{0,160}протокол)/iu
const disputedWinner = /не\s+(?:признан\S*|определ[её]н\S*)|отмен\S*\s+(?:протокол|результат)|протокол\S*\s+отмен/iu
const supplierBreach = /(?:в связи с|из-за|за)\s+(?:существенн\S*\s+)?нарушени\S*\s+(?:поставщиком|интегратором)\s+(?:срок|качеств|требован\S*\s+к\s+качеств)/iu
const buyerTermination = /заказчик\S*\s+(?:принял\s+решение\s+о\s+|в\s+одностороннем\s+порядке\s+)?расторг|решени\S*\s+заказчик\S*\s+о\s+расторж|расторгнут\S*\s+по\s+решению\s+заказчика|по\s+решению\s+заказчика\s+контракт\s+(?:был\s+)?расторгнут/iu
const tentativeDecision = /(?:не|планиру\S*|намерен\S*|проект\S*)\s+(?:решени\S*\s+)?(?:расторг|отказ)/iu
const roboticsPurchase = /(?:закупк|поставк)\S*\s+[^.!?]{0,60}(?:промышленн\S*\s+робот|роботизированн\S*\s+ячейк)|28\.99\.39\.210/iu
const pilotCodes = new Set(['26.51', '27.12', '27.90', '28.41', '28.49', '28.99', '33.12', '33.20', '62.01', '71.20', '72.19'])
const robotics = /промышленн\S*\s+робототехник/iu
const relatedIndustry = /приборостроени|промышленн\S*\s+автоматизац|автоматизаци\S*\s+производств|АСУ\s+ТП/iu
const quoteText = (value: string) => value.replace(/\s+/g, ' ')
const rulesById = new Map(triggerCatalog.map(rule => [rule.id, rule]))

function pilotIndustry(event: EventCard): 'robotics' | 'related' | null {
  const activityCode = event.identity.company?.okved_main?.trim().slice(0, 5)
  if (!activityCode || !pilotCodes.has(activityCode)) return null

  // The registry code narrows candidates; the source must also provide an industry fact.
  const industries = event.display_facts.filter(fact => fact.label === 'Отрасль')
  if (industries.some(fact => robotics.test(String(fact.value)))) return 'robotics'
  if (industries.some(fact => relatedIndustry.test(String(fact.value)))) return 'related'
  return null
}

export function actionFor(event: EventCard, today = dayKey()): ManagerAction | null {
  if (!event.id.startsWith('sample:')) return event.action ?? null
  if (event.lane !== 'ready' || event.modality !== 'fact' || event.identity.status !== 'verified'
    || !event.inn || !/^(?:\d{10}|\d{12})$/.test(event.inn)) return null

  const date = new Date(activityDate(event))
  if (Number.isNaN(date.getTime()) || date.getTime() < Date.parse(periodStart(30, today)) || dayKey(date) > today) return null

  const industry = pilotIndustry(event)
  if (!industry) return null

  const evidence = quoteText(event.description)
  const winner = event.event_type === 'tender_awarded' && verifiedWinner.test(evidence)
    && industry === 'robotics' && roboticsPurchase.test(evidence)
    && new RegExp(`(?:^|\\D)${event.inn}(?:\\D|$)`).test(evidence) && !disputedWinner.test(evidence)
  const termination = event.event_type === 'contract_cancelled' && buyerTermination.test(evidence)
    && supplierBreach.test(evidence) && !tentativeDecision.test(evidence)
  const rule = rulesById.get(winner ? 'T051' : termination ? 'T058' : '')
  if (!rule) return null

  // This is a suggested manager action, not a deadline set by the source.
  const urgent = termination && dayKey(date) === today
  return {
    rule,
    products: [],
    kind: termination ? 'risk' as const : 'offer' as const,
    urgency: urgent ? 'Проверить сегодня' : termination ? 'До следующего предложения' : 'При ближайшем контакте',
    importance: termination ? 'Высокая' as const : 'Средняя' as const,
    urgent,
    next: termination ? 'Проверить, вступило ли решение в силу, и запросить пояснение у компании.'
      : 'Уточнить статус подписания и потребность в финансировании исполнения заказа.',
    why: termination ? 'Расторжение связано с нарушением сроков или требований к качеству со стороны поставщика.'
      : 'В протоколе профильной закупки указан ИНН компании-победителя.',
  }
}
