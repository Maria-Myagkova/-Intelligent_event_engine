import { useEffect, useState } from 'react'
import { api } from './api'
import type { EventCard } from './radarData'

const articleTypes = new Set([
  'deployment', 'pilot_completed', 'investment_plan', 'expansion', 'support_awarded',
  'support_program', 'product_registry', 'product_announcement', 'business_expansion', 'industry_change',
])
const candidateLabels: Record<string, string> = {
  deployment: 'Внедрение', expansion: 'Запуск или расширение производства', pilot_completed: 'Завершённое испытание',
  investment_plan: 'План проекта', product_announcement: 'Анонс продукта', product_registry: 'Включение в реестр',
  support_awarded: 'Одобрение господдержки', support_program: 'Программа поддержки', no_target_event: 'Контекстная публикация',
  procurement_notice: 'Извещение о закупке', procurement_result: 'Итоги закупки', contract_signed: 'Подписание контракта',
}
type MlPublicationResult = { candidate: string; requires_review: boolean }

export function PublicationMl({ event }: { event: EventCard }) {
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<MlPublicationResult | null>(null)
  const [failed, setFailed] = useState(false)
  const title = event.title?.trim().slice(0, 600) ?? ''
  const excerpt = (event.evidence?.find(proof => proof.quote.trim() !== title)?.quote || event.description).slice(0, 1600)
  const enabled = articleTypes.has(event.event_type) && Boolean(title)
  useEffect(() => {
    if (!enabled || !attempt) return
    const request = new AbortController()
    setResult(null)
    setFailed(false)
    void api<MlPublicationResult>('/api/v1/radar/ml/publication', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, excerpt }), signal: request.signal,
    }).then(response => {
      if (!request.signal.aborted) setResult(response)
    }).catch(() => {
      if (!request.signal.aborted) setFailed(true)
    })
    return () => request.abort()
  }, [title, excerpt, attempt, enabled])

  if (!enabled) return null
  return <section className="rm-panel rm-ml-publication" aria-labelledby="ml-publication-title">
    <h2 id="ml-publication-title">Разбор публикации</h2>
    {!attempt || failed ? <button className="rm-secondary" type="button" onClick={() => setAttempt(value => value + 1)}>
      {failed ? 'Повторить анализ' : 'Проверить стадию моделью'}
    </button> : !result && <p className="rm-meta" role="status">Проверяем стадию…</p>}
    {failed && <p className="rm-meta" role="alert">Распознавание временно недоступно.</p>}
    {result && <div role="status">
      <p>Предложенный тип <strong>{candidateLabels[result.candidate] ?? 'Контекстная публикация'}</strong></p>
      <p className="rm-meta">{result.requires_review ? 'Стадия требует ручной проверки по источнику.'
        : 'Сверьте дату, стадию и роль компании с источником.'}</p>
    </div>}
  </section>
}
