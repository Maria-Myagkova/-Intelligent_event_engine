import type { EventCard } from './radarData'

export type Fact = EventCard['display_facts'][number]

export function isMetric({ label, value }: Fact) {
  const identifier = /(?:^|\s)(?:номер|код|идентификатор|инн|огрн|оквэд|дата|период)(?:\s|$)/iu
  const quantity = /^[+−-]?\d+(?:\s\d{3})*(?:[.,]\d+)?(?:\s*(?:₽|%|руб\.?|RUB|USD|EUR|[$€]|дн\.?|день|дня|дней))?$/iu
  return !identifier.test(label.trim()) && (typeof value === 'number' || quantity.test(value.trim()))
}
