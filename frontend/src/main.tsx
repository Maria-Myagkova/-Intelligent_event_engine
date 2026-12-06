import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Catalog, Events, History } from './Radar'
import { Dashboard } from './Dashboard'
import { EventDetail } from './EventDetail'
import { Access } from './Access'
import { Brand } from './Brand'
import type { SignedIn } from './Access'
import { dayKey, radarLink } from './radarData'
import { readWork, workKey } from './eventWork'
import type { EventWork } from './eventWork'
import './style.css'
import './radar.css'

const navigation = {
  events: { label: 'Лента событий', icon: 'events' },
  dashboard: { label: 'Дашборд', icon: 'dashboard' },
  history: { label: 'История', icon: 'history' },
  catalog: { label: 'Каталог триггеров', icon: 'catalog' },
}
type Section = keyof typeof navigation
type Route = { section: Section; id?: string }
function readRoute(hash = window.location.hash): Route {
  const [path, encodedId] = hash.slice(1).split('?')[0].split('/')
  const section = path === 'catalog' || path === 'history' || path === 'dashboard' ? path : 'events'
  try {
    const id = (path === 'signals' || path === section) && encodedId ? decodeURIComponent(encodedId) : undefined
    return { section, id: id && !/^(?:sample:|synthetic:|SYN-PSB-)/i.test(id) ? id : undefined }
  } catch {
    return { section }
  }
}

function App({ session, exit }: { session: SignedIn; exit: () => void }) {
  const storageKey = session.role === 'admin' ? workKey : `${workKey}:${session.actor}`
  const [route, setRoute] = useState(readRoute)
  const [visitedFeed, setVisitedFeed] = useState(route.section === 'events')
  const [work, setWork] = useState(() => readWork(storageKey) ?? new Map<string, EventWork>())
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
      if (event.key === storageKey || event.key === null) {
        const next = readWork(storageKey)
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
  }, [storageKey])

  function updateWork(id: string, value: EventWork | null) {
    const next = (storageAvailable && readWork(storageKey)) || new Map(work)
    if (value) next.set(id, value)
    else next.delete(id)
    try {
      localStorage.setItem(storageKey, JSON.stringify(Array.from(next)))
      setStorageAvailable(true)
    } catch {
      setStorageAvailable(false)
    }
    setWork(next)
  }

  function closeDetail() {
    if (readRoute().id) window.history.replaceState(window.history.state, '', radarLink(route.section, undefined))
    setRoute({ section: route.section })
    window.requestAnimationFrame(() => {
      if (document.activeElement === document.body) {
        document.getElementById(route.section === 'history' ? 'history-title' : 'events-title')
          ?.focus({ preventScroll: true })
      }
    })
  }

  const isDemo = session.role === 'demo'
  const roleLabel = session.role === 'admin' ? 'Администратор' : 'Сотрудник'
  const profileName = isDemo ? 'Демонстрация' : session.label?.trim() || roleLabel

  return <div id="radar-manager">
    <aside className="rm-sidebar">
      <Brand href={radarLink('events', undefined)} />
      <nav aria-label="Разделы">
        {Object.entries(navigation).map(([section, { label, icon }]) => <a key={section} href={radarLink(section, undefined)}
          aria-current={route.section === section ? 'page' : undefined}>
          <span className="rm-nav-icon" data-icon={icon} aria-hidden="true" />{label}
        </a>)}
      </nav>
      <div className="rm-session-actions">
        <div className="rm-session-profile">
          <span className="rm-session-avatar" aria-hidden="true">{Array.from(profileName)[0]?.toLocaleUpperCase('ru')}</span>
          <div className="rm-session-info">
            <strong>{profileName}</strong>
            <span className="rm-meta">{isDemo ? 'Публичные данные' : profileName !== roleLabel ? roleLabel : 'Вход по ключу'}</span>
          </div>
        </div>
        {session.role === 'admin' && <a className="rm-secondary" href="#admin">Ключи доступа</a>}
        <button className="rm-secondary" type="button" onClick={exit}>{isDemo ? 'Войти по ключу' : 'Выйти'}</button>
      </div>
    </aside>
    <main className="rm-main">
      {!storageAvailable && <p className="rm-storage-status" role="status">Статус работы доступен до закрытия страницы.</p>}
      {visitedFeed && <div hidden={route.section !== 'events'}>
        <Events work={work} today={today}
          onOpen={id => setRoute({ section: 'events', id })} />
      </div>}
      {route.section === 'dashboard' && <Dashboard today={today} work={work} />}
      {route.section === 'history' && <History work={work}
        onOpen={id => setRoute({ section: 'history', id })} />}
      {route.id && (route.section === 'events' || route.section === 'history') && (
        <EventDetail key={route.id} id={route.id} showMl={session.role !== 'demo'}
          work={work.get(route.id)} onWorkChange={value => updateWork(route.id!, value)} onClose={closeDetail} />
      )}
      {route.section === 'catalog' && <Catalog groupId={route.id} onGroupChange={id => {
        window.history.replaceState(window.history.state, '', radarLink('catalog', id))
        setRoute({ section: 'catalog', id })
      }} />}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<Access>{(session, exit) =>
  <App key={`${session.role}:${session.actor}`} session={session} exit={exit} />
}</Access>)
