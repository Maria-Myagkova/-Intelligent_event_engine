import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Catalog, Events, History } from './Radar'
import { Dashboard } from './Dashboard'
import { EventDetail } from './EventDetail'
import { Access } from './Access'
import type { SignedIn } from './Access'
import { CompanyProducts } from './CompanyProducts'
import { Brand, NavIcon } from './Brand'
import { dayKey, radarLink } from './radarData'
import { readWork, workKey } from './eventWork'
import type { EventWork } from './eventWork'
import './style.css'
import './radar.css'
import './psb.css'
import './eventDetail.css'

const navigation = {
  events: { label: 'Лента событий', icon: 'events' },
  products: { label: 'Продукты ПСБ', icon: 'products' },
  dashboard: { label: 'Дашборд', icon: 'dashboard' },
  history: { label: 'История', icon: 'history' },
  catalog: { label: 'Каталог триггеров', icon: 'catalog' },
}
type Section = keyof typeof navigation
const sidebarSections: Section[] = ['events', 'dashboard', 'history', 'catalog']
type Route = { section: Section; id?: string }
function readRoute(hash = window.location.hash): Route {
  const [path, encodedId] = hash.slice(1).split('?')[0].split('/')
  const section = path === 'catalog' || path === 'history' || path === 'dashboard' || path === 'products' ? path : 'events'
  try {
    const id = (path === 'signals' || path === section) && encodedId ? decodeURIComponent(encodedId) : undefined
    const trainingCompany = section === 'products' && /^SYN-PSB-\d{6}$/.test(id ?? '')
    return { section, id: id && (trainingCompany || !/^(?:sample:|synthetic:|SYN-PSB-)/i.test(id)) ? id : undefined }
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

  return <div id="radar-manager">
    <aside className="rm-sidebar">
      <a className="rm-brand-link" aria-label="ПСБ Радар — лента событий" href={radarLink('events', undefined)}><Brand /></a>
      <div className="rm-nav-label">Рабочее пространство</div>
      <nav aria-label="Разделы">
        {sidebarSections.map(section => <a key={section} href={radarLink(section, undefined)}
          aria-current={route.section === section ? 'page' : undefined}>
          <NavIcon name={navigation[section].icon} />{navigation[section].label}
        </a>)}
      </nav>
      <div className="rm-segment"><span>Отраслевой фокус</span><strong>Робототехника, автоматизация и приборостроение</strong><span className="rm-segment-tag">Корпоративный бизнес</span></div>
      <div className="rm-session-actions">
        <div className="rm-user"><span className="rm-avatar" aria-hidden="true">{session.role === 'demo' ? 'Д' : 'П'}</span><span><strong>{session.role === 'demo' ? 'Демонстрация' : session.label || 'Сотрудник ПСБ'}</strong><small>{session.role === 'admin' ? 'Администратор' : session.role === 'demo' ? 'Публичные данные' : 'Рабочий кабинет'}</small></span></div>
        {session.role === 'admin' && <a className="rm-secondary" href="#admin">Ключи доступа</a>}
        <button className="rm-secondary" type="button" onClick={exit}>{session.role === 'demo' ? 'Войти по ключу' : 'Выйти'}</button>
      </div>
    </aside>
    <div className="rm-workspace">
    <header className="rm-topbar"><div><span>Корпоративный бизнес</span><span aria-hidden="true">/</span><strong>{navigation[route.section].label}</strong></div><span className="rm-environment">{session.role === 'demo' ? 'Демо-режим' : 'Кабинет менеджера'}</span></header>
    <main className="rm-main">
      {!storageAvailable && <p className="rm-storage-status" role="status">Статус работы доступен до закрытия страницы.</p>}
      {visitedFeed && <div hidden={route.section !== 'events'}>
        <Events work={work} today={today}
          onOpen={id => setRoute({ section: 'events', id })} />
      </div>}
      {route.section === 'dashboard' && <Dashboard today={today} work={work} />}
      {route.section === 'products' && <CompanyProducts companyId={route.id} />}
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
    <footer className="rm-workspace-footer"><span>ПСБ Радар · События и возможности для бизнеса</span><span>Данные из открытых источников</span></footer>
    </div>
  </div>
}

createRoot(document.getElementById('root')!).render(<Access>{(session, exit) =>
  <App key={`${session.role}:${session.actor}`} session={session} exit={exit} />
}</Access>)
