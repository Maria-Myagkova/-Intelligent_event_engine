import { api, sourceUrl } from './api'
import { sampleEvents, sampleMode } from './sampleData'
import { triggerCatalog } from './triggerCatalog'

export type Lane = 'ready' | 'review' | 'market'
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
  lane: Lane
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

type RecordSource = 'eis' | 'trudvsem' | 'ervk'
type SourceRecord = {
  id: string
  source_id: RecordSource
  title: string
  kind: string
  inn: string | null
  description: string | null
  source_url: string | null
  published_at: string | null
  published_at_precision?: string | null
  source_as_of?: string | null
  observed_at: string
  text?: string
  facts: {
    purchase_number?: string
    contract_number?: string
    signed_on?: string | null
    stage?: string | null
    supplier_name?: string | null
    notice_price?: string | null
    amount?: string | null
    currency?: string | null
    company_name?: string | null
    work_places?: number | null
    created_on?: string | null
    job_title?: string | null
    applicant_name?: string | null
    notice_date?: string | null
    city?: string | null
    address?: string | null
  }
  company_resolution?: { status: string; company?: Company | null }
}

export const laneLabels: Record<Lane, string> = {
  ready: 'Компания установлена',
  review: 'На проверке',
  market: 'Рынок и программы',
}

export const eventLabels: Record<string, string> = {
  contract_signed: 'Подписан контракт',
  contract_cancelled: 'Расторгнут контракт',
  tender_awarded: 'Компания выиграла закупку',
  procurement_notice: 'Опубликовано извещение о закупке',
  procurement_contract: 'Карточка контракта',
  vacancy_observed: 'Опубликована вакансия',
  business_activity_notice: 'Подано уведомление о начале деятельности',
  tax_debt: 'Налоговая задолженность',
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
  return isSourceRecord(event.id) ? event.observed_at : event.source.published_at ?? event.observed_at
}

export const isSourceRecord = (id: string) => id.startsWith('eis:') || id.startsWith('record:')

export type Page = { items: EventCard[]; next: number | null }
type ApiPage<T> = { items: T[]; total: number }
export type Stream = (offset: number, signal: AbortSignal) => Promise<Page>
type EventWindow = { since: string; until?: string }
const pageSize = 30

function windowedStream(window: EventWindow, load: (offset: number, signal: AbortSignal) => Promise<ApiPage<EventCard>>): Stream {
  const since = Date.parse(window.since)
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

export function radarStream(lane: Lane, window: EventWindow, eventType?: string): Stream {
  return windowedStream(window, (offset, signal) => {
    if (sampleMode) {
      const items = sampleEvents(dayKey()).filter(event => event.lane === lane && (!eventType || event.event_type === eventType))
      return Promise.resolve({ items: items.slice(offset, offset + pageSize), total: items.length })
    }
    const params = new URLSearchParams({ lane, offset: String(offset), limit: String(pageSize) })
    if (eventType) params.set('event_type', eventType)
    return api<ApiPage<EventCard>>(`/api/v1/radar/events?${params}`, { signal })
  })
}

const sourceNames: Record<RecordSource, string> = { eis: 'ЕИС', trudvsem: 'Работа России', ervk: 'ЕРВК' }

function sourceCard(record: SourceRecord): EventCard {
  const facts = record.facts
  const company = record.company_resolution?.company
  const notice = record.kind === 'procurement_notice'
  const contract = record.kind === 'procurement_contract'
  const amount = notice ? facts.notice_price : facts.amount
  const rows = notice || contract ? [
    { label: 'Номер закупки', value: facts.purchase_number },
    { label: 'Номер контракта', value: facts.contract_number },
    { label: 'Сумма', value: amount == null ? null : `${amount} ${facts.currency ?? ''}`.trim() },
    { label: 'Стадия', value: facts.stage },
  ] : record.kind === 'vacancy_observed' ? [
    { label: 'Должность', value: facts.job_title },
    { label: 'Число рабочих мест', value: facts.work_places },
  ] : [
    { label: 'Город', value: facts.city },
    { label: 'Адрес', value: facts.address },
  ]

  return {
    id: (record.source_id === 'eis' ? 'eis:' : 'record:') + record.id,
    lane: !notice && record.company_resolution?.status === 'resolved' && (!contract || facts.signed_on) ? 'ready' : 'review',
    event_type: contract && facts.signed_on ? 'contract_signed' : record.kind,
    subject: company?.name ?? facts.supplier_name ?? facts.company_name ?? facts.applicant_name ?? record.title,
    inn: record.inn,
    description: record.text ?? record.description ?? record.title,
    modality: 'fact',
    period: facts.signed_on ?? facts.created_on ?? facts.notice_date ?? null,
    observed_at: record.observed_at,
    source: {
      name: sourceNames[record.source_id],
      url: record.source_url,
      published_at: record.published_at,
      published_at_precision: record.published_at_precision,
      source_as_of: record.source_as_of,
    },
    display_facts: rows.flatMap(({ label, value }) => value == null || value === '' ? [] : [{ label, value }]),
    review_reasons: notice
      ? ['В извещении нет подтверждения победителя и подписанного контракта.']
      : company ? [] : ['Нужна сверка компании с реестром МСП.'],
    identity: { status: record.company_resolution?.status, company, evidence: [] },
  }
}

export function sourceStream(source: RecordSource, window: EventWindow): Stream {
  return windowedStream(window, async (offset, signal) => {
    if (sampleMode) return { items: [], total: 0 }
    const params = new URLSearchParams({ source_id: source, since: window.since, limit: String(pageSize), offset: String(offset) })
    const result = await api<ApiPage<SourceRecord>>(`/api/v1/source-records?${params}`, { signal })
    return { items: result.items.map(sourceCard), total: result.total }
  })
}

export async function loadEvent(id: string, signal: AbortSignal): Promise<EventCard> {
  if (sampleMode) {
    const event = sampleEvents(dayKey()).find(event => event.id === id)
    if (!event) throw new Error('Событие не найдено')
    return event
  }
  if (isSourceRecord(id)) {
    const record = await api<SourceRecord>(`/api/v1/source-records/${encodeURIComponent(id.slice(id.indexOf(':') + 1))}`, { signal })
    return sourceCard(record)
  }
  return api<EventCard>(`/api/v1/radar/events/${encodeURIComponent(id)}`, { signal })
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

export function actionFor(event: EventCard, today = dayKey()) {
  if (event.lane !== 'ready' || event.modality !== 'fact' || event.identity.status !== 'verified'
    || !event.inn || !/^(?:\d{10}|\d{12})$/.test(event.inn)) return null
  if (!(sampleMode && event.id.startsWith('sample:'))) {
    const link = sourceUrl(event.source.url)
    if (!link) return null
    const host = new URL(link).hostname
    if (host !== 'zakupki.gov.ru' && !host.endsWith('.zakupki.gov.ru')) return null
  }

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

export type ManagerAction = NonNullable<ReturnType<typeof actionFor>>
