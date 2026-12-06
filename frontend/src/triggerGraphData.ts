import type { EventCard } from './radarData'

export const contractStages = [
  { id: 'T051', title: 'Победа в закупке', check: 'Нужен протокол с победителем, ИНН поставщика и номером закупки.' },
  { id: 'T052', title: 'Подписание контракта', check: 'Сверьте номер контракта, поставщика, предмет, цену и статус в ЕИС.' },
  { id: 'T102', title: 'Монтаж и пусконаладка', check: 'Нужен акт монтажа или пусконаладки с привязкой к этому контракту.' },
  { id: 'T103', title: 'Приёмка этапа или поставки', check: 'Нужен документ о приёмке с датой, результатом и номером этого контракта.' },
  { id: 'T058', title: 'Расторжение контракта', check: 'Нужно решение о расторжении: дата, основание и номер контракта.' },
  { id: 'T059', title: 'Проверка записи в РНП', check: 'Нужна запись в РНП по ИНН поставщика и соответствующей закупке.' },
] as const

export function eventTriggerId(event: EventCard) {
  const fallback = event.action?.rule.id
  return event.trigger_id || (fallback?.startsWith('T') ? fallback : undefined)
}

export function eventEvidenceStatus(event: EventCard): { label: string; tone: 'ok' | 'warm' | 'neutral' } {
  if (/^(?:synthetic:|sample:)/.test(event.id)) return { label: 'Учебная запись', tone: 'neutral' }
  if (event.modality === 'review') return { label: 'Требует проверки', tone: 'warm' }
  if (event.modality === 'plan') return { label: 'План', tone: 'neutral' }
  if (event.modality === 'hypothesis') return { label: 'Гипотеза', tone: 'neutral' }
  if (event.modality === 'fact' && event.identity.status === 'verified') return { label: 'Подтверждено', tone: 'ok' }
  return { label: 'Данные публикации', tone: 'neutral' }
}

function projectReferences(event: EventCard) {
  const references = new Set<string>()
  for (const fact of event.display_facts) {
    const label = fact.label.toLocaleLowerCase('ru').trim()
    const value = String(fact.value).trim()
    if (!value) continue
    if (['реестровый номер', 'номер контракта'].includes(label)) references.add(`contract:${value}`)
    if (label === 'номер закупки') references.add(`procurement:${value}`)
  }
  try {
    const url = new URL(event.source.url ?? '')
    if (url.hostname === 'zakupki.gov.ru' || url.hostname.endsWith('.zakupki.gov.ru')) {
      const contract = url.searchParams.get('reestrNumber')
      const procurement = url.searchParams.get('regNumber')
      if (contract) references.add(`contract:${contract}`)
      if (procurement) references.add(`procurement:${procurement}`)
    }
  } catch { /* A missing source URL cannot establish a project relationship. */ }
  return references
}

export function stageEvidence(current: EventCard, events: readonly EventCard[], stageId: string) {
  const references = projectReferences(current)
  return events.filter(event => {
    if (eventTriggerId(event) !== stageId) return false
    if (event.id === current.id) return true
    if (!current.inn || event.inn !== current.inn || !references.size) return false
    return [...projectReferences(event)].some(reference => references.has(reference))
  }).sort((a, b) => (b.source.published_at ?? b.observed_at).localeCompare(a.source.published_at ?? a.observed_at))
}

type ContextNode = {
  id: 'event' | 'trigger' | 'action'
  code: string
  title: string
  caption: string
  status: ReturnType<typeof eventEvidenceStatus>
}

export function eventGraphNodes(event: EventCard, triggerName?: string): ContextNode[] {
  const trigger = eventTriggerId(event)
  return [
    { id: 'event', code: 'Источник', title: event.title || event.subject,
      caption: event.source.name || 'Публикация источника', status: eventEvidenceStatus(event) },
    { id: 'trigger', code: trigger || 'Триггер', title: triggerName || (trigger ? `Триггер ${trigger}` : 'Триггер не назначен'),
      caption: trigger ? 'Условия и проверка события' : 'Уточните компанию и стадию',
      status: { label: trigger ? 'Назначен' : 'Нужна проверка', tone: trigger ? 'neutral' : 'warm' } },
    { id: 'action', code: 'Действие', title: event.action?.next || 'Проверить публикацию и применимость к компании',
      caption: 'Следующий шаг менеджера',
      status: { label: event.action ? 'Есть рекомендация' : 'Проверка', tone: 'neutral' } },
  ]
}
