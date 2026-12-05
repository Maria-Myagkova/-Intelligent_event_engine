import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Catalog, Events, History } from './Radar'
import { EventDetail } from './EventDetail'
import { Activity } from './Activity'
import { Scoring } from './Scoring'
import { api } from './api'
import { dayKey, radarLink } from './radarData'
import type { DataMode } from './radarData'
import { readWork, workKey } from './eventWork'
import type { EventWork } from './eventWork'
import './style.css'
import './radar.css'

const navigation = {
  events: { label: 'Лента событий', icon: 'events' },
  history: { label: 'История', icon: 'history' },
  catalog: { label: 'Каталог триггеров', icon: 'catalog' },
  scoring: { label: 'Скоринг', icon: 'scoring' },
}
type Section = keyof typeof navigation
type Route = { section: Section; id?: string; mode: DataMode }
function readRoute(hash = window.location.hash): Route {
  const [fragment, search] = hash.slice(1).split('?')
  const [path, encodedId] = fragment.split('/')
  const section = path === 'catalog' || path === 'history' || path === 'scoring' ? path : 'events'
  const query = new URLSearchParams(window.location.search)
  const requestedMode = new URLSearchParams(search).get('mode') ?? query.get('mode')
  const mode = requestedMode === 'synthetic' || requestedMode === 'sample' || requestedMode === 'real'
    ? requestedMode : requestedMode !== 'mixed' && query.get('data') === 'live' ? 'real' : 'mixed'
  try {
    // Older links from both sections still open the same event in the unified feed.
    const id = (path === 'signals' || path === section) && encodedId ? decodeURIComponent(encodedId) : undefined
    return { section, id, mode: id?.startsWith('sample:') && section === 'events' ? 'sample' : mode }
  } catch {
    return { section, mode }
  }
}

function App() {
  const [route, setRoute] = useState(readRoute)
  const [visitedFeed, setVisitedFeed] = useState(route.section === 'events')
  const [work, setWork] = useState(() => readWork() ?? new Map<string, EventWork>())
  const [today, setToday] = useState(() => dayKey())
  const [storageAvailable, setStorageAvailable] = useState(true)
  const [archiveDay, setArchiveDay] = useState('')
  const [archiveError, setArchiveError] = useState(false)
  const displayDay = route.mode === 'synthetic' ? archiveDay : today

  useEffect(() => {
    if (route.mode !== 'synthetic') return
    const request = new AbortController()
    setArchiveError(false)
    void api<{ as_of: string }>('/api/v1/radar/synthetic/clock', { signal: request.signal })
      .then(result => { if (!request.signal.aborted) setArchiveDay(result.as_of) })
      .catch(() => { if (!request.signal.aborted) setArchiveError(true) })
    return () => request.abort()
  }, [route.mode])

  useEffect(() => {
    function syncRoute(event: HashChangeEvent) {
      const next = readRoute()
      setRoute(next)
      if (next.section === 'events') setVisitedFeed(true)
      const previous = readRoute(new URL(event.oldURL).hash).section
      if (previous !== next.section) window.scrollTo(0, 0)
    }
    function syncWork(event: StorageEvent) {
      if (event.key === workKey || event.key === null) {
        const next = readWork()
        if (next) setWork(next)
      }
    }
    window.addEventListener('hashchange', syncRoute)
    window.addEventListener('storage', syncWork)
    const timer = window.setInterval(() => setToday(dayKey()), 60_000)
    return () => {
      window.removeEventListener('hashchange', syncRoute)
      window.removeEventListener('storage', syncWork)
      window.clearInterval(timer)
    }
  }, [])

  function updateWork(id: string, value: EventWork | null) {
    const next = (storageAvailable && readWork()) || new Map(work)
    if (value) next.set(id, value)
    else next.delete(id)
    try {
      localStorage.setItem(workKey, JSON.stringify(Array.from(next)))
      setStorageAvailable(true)
    } catch {
      setStorageAvailable(false)
    }
    setWork(next)
  }

  function closeDetail() {
    if (readRoute().id) window.history.replaceState(window.history.state, '', radarLink(route.section, undefined, route.mode))
    setRoute({ section: route.section, mode: route.mode })
    window.requestAnimationFrame(() => {
      if (document.activeElement === document.body) {
        document.getElementById(route.section === 'history' ? 'history-title' : 'events-title')
          ?.focus({ preventScroll: true })
      }
    })
  }

  return <div id="radar-manager">
    <aside className="rm-sidebar">
      <a className="rm-brand" href={radarLink('events', undefined, route.mode)}><span className="rm-mark" aria-hidden="true" />ПСБ Радар</a>
      <nav aria-label="Разделы">
        {Object.entries(navigation).map(([section, { label, icon }]) => <a key={section} href={radarLink(section, undefined, route.mode)}
          aria-current={route.section === section ? 'page' : undefined}>
          <span className="rm-nav-icon" data-icon={icon} aria-hidden="true" />{label}
        </a>)}
      </nav>
      <div className="rm-segment"><span>Сегмент</span><strong>Робототехника, автоматизация и приборостроение</strong></div>
    </aside>
    <main className="rm-main">
      {!storageAvailable && <p className="rm-storage-status" role="status">Статус работы доступен до закрытия страницы.</p>}
      {route.section === 'events' && route.mode !== 'sample' && route.mode !== 'synthetic' && <Activity mode={route.mode} />}
      {route.section === 'events' && !displayDay && <p className="rm-empty" role={archiveError ? 'alert' : 'status'}>
        {archiveError ? 'Архив наблюдений сейчас недоступен.' : 'Загружаем архив наблюдений…'}
      </p>}
      {visitedFeed && displayDay && <div hidden={route.section !== 'events'}>
        <Events key={route.mode} work={work} today={displayDay} mode={route.mode}
          onOpen={id => setRoute({ section: 'events', id, mode: route.mode })} />
      </div>}
      {route.section === 'history' && <History work={work} mode={route.mode}
        onOpen={id => setRoute({ section: 'history', id, mode: route.mode })} />}
      {route.id && (route.section === 'events' || route.section === 'history') && (
        <EventDetail key={`${route.mode}:${route.id}`} id={route.id} today={displayDay || today} mode={route.mode}
          work={work.get(route.id)} onWorkChange={value => updateWork(route.id!, value)} onClose={closeDetail} />
      )}
      {route.section === 'catalog' && <Catalog groupId={route.id} mode={route.mode} onGroupChange={id => {
        window.history.replaceState(window.history.state, '', radarLink('catalog', id, route.mode))
        setRoute({ section: 'catalog', id, mode: route.mode })
      }} />}
      {route.section === 'scoring' && <Scoring key={route.id}
        requestedInn={route.id?.startsWith('SYN-PSB-') ? undefined : route.id}
        requestedCompanyId={route.id?.startsWith('SYN-PSB-') ? route.id : undefined} />}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
