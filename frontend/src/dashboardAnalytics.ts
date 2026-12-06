import type { EventCard } from './radarData'
import type { EventWork } from './eventWork'

export function dashboardAnalytics(events: readonly EventCard[], work: ReadonlyMap<string, EventWork>) {
  const recommendations = events.filter(event => event.action)
  const queue = recommendations.filter(event => !work.has(event.id)).sort((a, b) =>
    Number(Boolean(b.action?.urgent)) - Number(Boolean(a.action?.urgent))
    || Number(b.action?.importance === 'Высокая') - Number(a.action?.importance === 'Высокая')
    || Date.parse(b.source.published_at ?? b.observed_at) - Date.parse(a.source.published_at ?? a.observed_at)
    || a.id.localeCompare(b.id),
  )
  const companies = new Set(events.flatMap(event => {
    const inn = event.identity.company?.inn || event.inn
    return inn && /^(?:\d{10}|\d{12})$/.test(inn) ? [inn] : []
  })).size
  const verified = events.filter(event => event.identity.status === 'verified').length
  const active = events.filter(event => work.get(event.id)?.status === 'active').length
  const completed = events.filter(event => work.get(event.id)?.status === 'completed').length

  return {
    companies, verified, active, completed, queue,
    newEvents: events.length - active - completed,
    urgent: queue.filter(event => event.action?.urgent).length,
    verifiedShare: events.length ? verified / events.length : null,
    breakdown: [
      { kind: 'offer', label: 'Предложения продуктов', count: recommendations.filter(event => event.action?.kind === 'offer').length },
      { kind: 'hypothesis', label: 'Продуктовые гипотезы', count: recommendations.filter(event => event.action?.kind === 'hypothesis').length },
      { kind: 'risk', label: 'Проверка рисков', count: recommendations.filter(event => event.action?.kind === 'risk').length },
      { kind: 'clarify', label: 'Уточнение данных', count: recommendations.filter(event => event.action?.kind === 'clarify').length },
    ],
    recommendationCount: recommendations.length,
  }
}
