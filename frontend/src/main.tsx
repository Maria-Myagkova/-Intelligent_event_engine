import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Catalog, Events, History } from './Radar'
import { EventDetail } from './EventDetail'
import { dayKey } from './radarData'
import { readWork, workKey } from './eventWork'
import type { EventWork } from './eventWork'
import './style.css'
import './radar.css'

const navigation = {
  events: { label: 'Лента событий', icon: 'events' },
  history: { label: 'История', icon: 'history' },
  catalog: { label: 'Каталог триггеров', icon: 'catalog' },
}
type Section = keyof typeof navigation
type Route = { section: Section; id?: string }
function readRoute(hash = window.location.hash): Route {
  const [path, id] = hash.slice(1).split('/')
  const section = path === 'catalog' || path === 'history' ? path : 'events'
  try {
    // Older links from both sections still open the same event in the unified feed.
    return { section, id: (path === 'signals' || path === section) && id ? decodeURIComponent(id) : undefined }
  } catch {
    return { section }
  }
}

function App() {
  const [route, setRoute] = useState(readRoute)
  const [visitedFeed, setVisitedFeed] = useState(route.section === 'events')
  const [work, setWork] = useState(() => readWork() ?? new Map<string, EventWork>())
  const [today, setToday] = useState(() => dayKey())
  const [storageAvailable, setStorageAvailable] = useState(true)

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
    if (readRoute().id) window.history.replaceState(window.history.state, '', `#${route.section}`)
    setRoute({ section: route.section })
    window.requestAnimationFrame(() => {
      if (document.activeElement === document.body) {
        document.getElementById(route.section === 'history' ? 'history-title' : 'events-title')
          ?.focus({ preventScroll: true })
      }
    })
  }

  return <div id="radar-manager">
    <aside className="rm-sidebar">
      <a className="rm-brand" href="#events"><span className="rm-mark" aria-hidden="true" />ПСБ Радар</a>
      <nav aria-label="Разделы">
        {Object.entries(navigation).map(([section, { label, icon }]) => <a key={section} href={`#${section}`}
          aria-current={route.section === section ? 'page' : undefined}>
          <span className="rm-nav-icon" data-icon={icon} aria-hidden="true" />{label}
        </a>)}
      </nav>
      <div className="rm-segment"><span>Сегмент</span><strong>Робототехника, автоматизация и приборостроение</strong></div>
    </aside>
    <main className="rm-main">
      {!storageAvailable && <p className="rm-storage-status" role="status">Статус работы доступен до закрытия страницы.</p>}
      {visitedFeed && <div hidden={route.section !== 'events'}>
        <Events work={work} today={today} onOpen={id => setRoute({ section: 'events', id })} />
      </div>}
      {route.section === 'history' && <History work={work} onOpen={id => setRoute({ section: 'history', id })} />}
      {route.id && route.section !== 'catalog' && (
        <EventDetail key={route.id} id={route.id} today={today}
          work={work.get(route.id)} onWorkChange={value => updateWork(route.id!, value)} onClose={closeDetail} />
      )}
      {route.section === 'catalog' && <Catalog groupId={route.id} onGroupChange={id => {
        window.history.replaceState(window.history.state, '', id ? `#catalog/${encodeURIComponent(id)}` : '#catalog')
        setRoute({ section: 'catalog', id })
      }} />}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
