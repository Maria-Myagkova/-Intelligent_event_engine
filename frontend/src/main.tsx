import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Catalog, Events, Signals } from './Radar'
import { EventDetail } from './EventDetail'
import { Activity } from './Activity'
import { Scoring } from './Scoring'
import { dayKey, formatDay, radarLink } from './radarData'
import type { DataMode } from './radarData'
import { api } from './api'
import './style.css'
import './radar.css'

const navigation = {
  signals: 'Сигналы',
  events: 'Все события',
  catalog: 'Каталог триггеров',
  scoring: 'Скоринг',
}
type Section = keyof typeof navigation
type Route = { section: Section; id?: string; mode: DataMode }
const workKey = 'psb-radar.work.v1'

function readRoute(): Route {
  const [path, search] = window.location.hash.slice(1).split('?')
  const [section, id] = path.split('/')
  const requestedMode = new URLSearchParams(search).get('mode') ?? new URLSearchParams(window.location.search).get('mode')
  const mode = requestedMode === 'synthetic' ? 'synthetic' : 'real'
  if (section === 'signals' || section === 'events' || section === 'scoring') {
    try {
      return { section, mode, id: id && decodeURIComponent(id) }
    } catch {
      return { section, mode }
    }
  }
  if (section === 'catalog') return { section, mode }
  return { section: 'signals', mode }
}

function storedWork(): Set<string> | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(workKey) ?? '[]')
    return new Set(Array.isArray(value) ? value.filter(item => typeof item === 'string') : [])
  } catch {
    return null
  }
}

function App() {
  const [route, setRoute] = useState(readRoute)
  const [visited, setVisited] = useState(() => new Set<Section>([route.section]))
  const [work, setWork] = useState(() => storedWork() ?? new Set<string>())
  const [today, setToday] = useState(() => dayKey())
  const [storageAvailable, setStorageAvailable] = useState(true)
  const [syntheticDay, setSyntheticDay] = useState('')
  const [modeError, setModeError] = useState('')
  const displayDay = route.mode === 'synthetic' ? syntheticDay : today

  useEffect(() => {
    if (route.mode !== 'synthetic') return
    const controller = new AbortController()
    const { signal } = controller
    setModeError('')
    void api<{ as_of: string }>('/api/v1/radar/synthetic/clock', { signal })
      .then(data => { if (!signal.aborted) setSyntheticDay(data.as_of) })
      .catch(error => { if (!signal.aborted) setModeError(error.message) })
    return () => controller.abort()
  }, [route.mode])

  useEffect(() => {
    function syncRoute() {
      const next = readRoute()
      setRoute(next)
      setVisited(current => new Set(current).add(next.section))
      window.scrollTo(0, 0)
    }
    function syncWork(event: StorageEvent) {
      if (event.key === workKey || event.key === null) {
        const next = storedWork()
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

  function toggleWork(id: string) {
    const next = (storageAvailable && storedWork()) || new Set(work)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    try {
      localStorage.setItem(workKey, JSON.stringify(Array.from(next)))
    } catch {
      setStorageAvailable(false)
    }
    setWork(next)
  }

  return <div id="radar-manager">
    <header className="rm-top">
      <a className="rm-brand" href={radarLink('signals', undefined, route.mode)}><span className="rm-mark" aria-hidden="true" />ПСБ Радар</a>
      <nav aria-label="Разделы">
        {Object.entries(navigation).map(([section, label]) => <a key={section} href={radarLink(section, undefined, route.mode)}
          aria-current={route.section === section ? 'page' : undefined}>{label}</a>)}
      </nav>
      <div className="rm-inline" aria-label="Режим данных">
        <a className={route.mode === 'real' ? 'rm-primary' : 'rm-secondary'}
          aria-current={route.mode === 'real' ? 'true' : undefined}
          href={radarLink(route.section, undefined, 'real')}>Данные пилота</a>
        <a className={route.mode === 'synthetic' ? 'rm-primary' : 'rm-secondary'}
          aria-current={route.mode === 'synthetic' ? 'true' : undefined}
          href={radarLink(route.section, undefined, 'synthetic')}>Синтетика</a>
      </div>
    </header>
    <main className="rm-main">
      {route.mode === 'real' ? <Activity /> : <p className="rm-meta rm-mode-note" role="status">
        Синтетика · учебный режим{syntheticDay && ` · срез на ${formatDay(syntheticDay)}`}
      </p>}
      {route.mode === 'synthetic' && modeError && <p role="alert">{modeError}</p>}
      {!displayDay && !modeError && route.section !== 'scoring' && <p role="status">Загружаем синтетические данные…</p>}
      {!storageAvailable && <p className="rm-storage-status" role="status">Статус работы доступен до закрытия страницы.</p>}
      {displayDay && visited.has('signals') && <div hidden={route.section !== 'signals' || Boolean(route.id)}>
        <Signals key={route.mode} work={work} today={displayDay} mode={route.mode} />
      </div>}
      {displayDay && visited.has('events') && <div hidden={route.section !== 'events' || Boolean(route.id)}>
        <Events key={route.mode} today={displayDay} mode={route.mode} />
      </div>}
      {route.id && (route.section === 'signals' || route.section === 'events') && (
        <EventDetail key={`${route.mode}:${route.id}`} id={route.id} section={route.section} mode={route.mode}
          active={work.has(route.id)} toggle={() => toggleWork(route.id!)} />
      )}
      {route.section === 'catalog' && <Catalog />}
      {route.section === 'scoring' && <Scoring key={`${route.mode}:${route.id ?? ''}`}
        requestedInn={route.mode === 'real' ? route.id : undefined}
        requestedCompanyId={route.mode === 'synthetic' ? route.id : undefined} />}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
