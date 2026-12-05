import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Catalog, Events, Signals } from './Radar'
import { EventDetail } from './EventDetail'
import { Activity } from './Activity'
import { Scoring } from './Scoring'
import { dayKey } from './radarData'
import './style.css'
import './radar.css'

const navigation = {
  signals: 'Сигналы',
  events: 'Все события',
  catalog: 'Каталог триггеров',
  scoring: 'Скоринг',
}
type Section = keyof typeof navigation
type Route = { section: Section; id?: string }
const workKey = 'psb-radar.work.v1'

function readRoute(): Route {
  const [section, id] = window.location.hash.slice(1).split('/')
  if (section === 'signals' || section === 'events' || section === 'scoring') {
    try {
      return { section, id: id && decodeURIComponent(id) }
    } catch {
      return { section }
    }
  }
  if (section === 'catalog') return { section }
  return { section: 'signals' }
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
      <a className="rm-brand" href="#signals"><span className="rm-mark" aria-hidden="true" />ПСБ Радар</a>
      <nav aria-label="Разделы">
        {Object.entries(navigation).map(([section, label]) => <a key={section} href={`#${section}`}
          aria-current={route.section === section ? 'page' : undefined}>{label}</a>)}
      </nav>
      {route.section === 'signals' && <span className="rm-segment">Робототехника, автоматизация и приборостроение</span>}
    </header>
    <main className="rm-main">
      <Activity />
      {!storageAvailable && <p className="rm-storage-status" role="status">Статус работы доступен до закрытия страницы.</p>}
      {visited.has('signals') && <div hidden={route.section !== 'signals' || Boolean(route.id)}>
        <Signals work={work} today={today} />
      </div>}
      {visited.has('events') && <div hidden={route.section !== 'events' || Boolean(route.id)}>
        <Events today={today} />
      </div>}
      {route.id && (route.section === 'signals' || route.section === 'events') && (
        <EventDetail key={route.id} id={route.id} section={route.section}
          active={work.has(route.id)} toggle={() => toggleWork(route.id!)} />
      )}
      {route.section === 'catalog' && <Catalog />}
      {route.section === 'scoring' && <Scoring key={route.id} requestedInn={route.id} />}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
