
import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import { Badge } from './Radar'
import { formatStamp, radarLink } from './radarData'
import type { DataMode } from './radarData'

type Notification = {
  id: number; event_id: string; event: string; company: string; signal: string
  inn: string; created_at: string; read_at?: string; kind: 'risk' | 'offer' | 'event'
}
type Inbox = { items: Notification[]; unread: number }
type Source = {
  id: string; status: string; last_attempt?: string; last_success?: string
  records?: number; detail?: string
}
type Sources = { live: boolean; items: Source[] }
const statuses: Record<string, string> = {
  ok: 'Работает', partial: 'Ограниченный охват', error: 'Ошибка', waiting: 'Ожидает проверки',
}

export function Activity({ mode }: { mode: DataMode }) {
  const [inbox, setInbox] = useState<Inbox>({ items: [], unread: 0 })
  const [sources, setSources] = useState<Sources | null>(null)
  const [problem, setProblem] = useState('')
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)

  const reload = useCallback(async (signal?: AbortSignal) => {
    try {
      const [nextInbox, nextSources] = await Promise.all([
        api<Inbox>('/api/v1/radar/notifications', { signal }),
        api<Sources>('/api/v1/radar/sources', { signal }),
      ])
      if (!signal?.aborted) {
        setInbox(nextInbox)
        setSources(nextSources)
        setProblem('')
      }
    } catch {
      if (!signal?.aborted) setProblem('Статусы источников и уведомления временно недоступны.')
    }
  }, [])

  useEffect(() => {
    const request = new AbortController()
    void reload(request.signal)
    const timer = window.setInterval(() => void reload(request.signal), 10_000)
    return () => { request.abort(); window.clearInterval(timer) }
  }, [reload])

  async function refresh() {
    setBusy(true)
    try {
      await api('/api/v1/radar/refresh', { method: 'POST' })
      setStatus('Сбор запрошен. Результаты появятся в ленте автоматически.')
      await reload()
    } catch (error) {
      setStatus(error instanceof Error ? error.message : 'Не удалось запустить обновление.')
    } finally {
      setBusy(false)
    }
  }

  async function markRead() {
    if (!inbox.items.length) return
    try {
      await api('/api/v1/radar/notifications/read?through=' + inbox.items[0].id, { method: 'POST' })
      await reload()
    } catch {
      setProblem('Не удалось отметить уведомления прочитанными.')
    }
  }

  return <section className="rm-activity" aria-label="Обновление и уведомления">
    <div className="rm-inline">
      <span className="rm-meta">{sources?.live ? 'Автоматический сбор включён'
        : sources ? 'Автоматический сбор выключен' : 'Проверка статуса источников'}</span>
      <button className="rm-secondary" type="button" onClick={() => void refresh()}
        disabled={busy || !sources?.live}>Проверить источники</button>
    </div>
    <div className="rm-activity-panels">
      <details className="rm-panel rm-activity-panel">
        <summary>Уведомления {inbox.unread > 0 && <Badge tone="warm">{inbox.unread} новых</Badge>}</summary>
        {!inbox.items.length && <p className="rm-meta">После очередной проверки здесь появятся новые события, рекомендации и риски.</p>}
        {inbox.unread > 0 && <button className="rm-secondary" type="button" onClick={() => void markRead()}>Прочитать все</button>}
        {inbox.items.map(item => <a className="rm-inbox-item" href={radarLink(item.kind === 'event' ? 'events' : 'signals', item.event_id, mode)} key={item.id}>
          <strong>{item.company} · {item.event}</strong>
          <span>{item.signal}</span>
          <span className="rm-meta">{formatStamp(item.created_at)} · ИНН {item.inn}{item.read_at ? '' : ' · Новое'}</span>
        </a>)}
      </details>
      <details className="rm-panel rm-activity-panel">
        <summary>Состояние источников</summary>
        {sources?.items.map(source => <div className="rm-source-row" key={source.id}>
          <strong>{source.id}</strong>
          <Badge tone={source.status === 'ok' ? 'ok' : source.status === 'error' ? 'risk' : 'warm'}>{statuses[source.status]}</Badge>
          {source.last_success && <span className="rm-meta">Успешное чтение {formatStamp(source.last_success)}</span>}
          {source.detail && <p className="rm-meta">{source.status === 'error' ? 'Последний запрос завершился ошибкой. Ранее полученные данные сохранены.' : source.detail}</p>}
        </div>)}
      </details>
    </div>
    {(problem || status) && <p className="rm-meta" role="status">{problem || status}</p>}
  </section>
}
