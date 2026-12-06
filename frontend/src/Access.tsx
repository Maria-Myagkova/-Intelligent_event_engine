import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { api } from './api'
import './access.css'

const accessApi = '/api/v1/access'
type Session = { role: 'anonymous'; admin_available?: boolean }
  | { role: 'admin' | 'employee' | 'demo'; actor: string; label?: string }
export type SignedIn = Exclude<Session, { role: 'anonymous' }>
type AccessKey = { id: string; label: string; created_at: number; revoked_at?: number | null }
type IssuedKey = AccessKey & { key: string }

function errorText(error: unknown) {
  return error instanceof Error ? error.message : 'Запрос не удалось выполнить.'
}

function Brand() {
  return <span className="rm-brand"><span className="rm-mark" aria-hidden="true" />ПСБ Радар</span>
}

function AccessFrame({ children }: { children: ReactNode }) {
  return <div id="radar-manager" className="rm-access">
    <main className="rm-panel rm-access-card"><Brand />{children}</main>
  </div>
}

function SignIn({ admin, available, onLogin }: { admin: boolean; available?: boolean; onLogin: (session: SignedIn) => void }) {
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function enter(asDemo = false) {
    setBusy(true)
    setError('')
    try {
      const session = await api<SignedIn>(`${accessApi}/${asDemo ? 'demo' : 'login'}`, {
        method: 'POST',
        ...(asDemo ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key, admin }) }),
      })
      onLogin(session)
    } catch (failure) {
      setError(errorText(failure))
    } finally { setBusy(false) }
  }

  return <AccessFrame>
    <div className="rm-access-intro">
      <h1>{admin ? 'Вход администратора' : 'Вход для сотрудников'}</h1>
      <p>{admin ? <>Вставьте ключ администратора или всю строку <code>RADAR_ADMIN_KEY=…</code> из настроек.</>
        : 'Введите ключ доступа, выданный администратором.'}</p>
    </div>
    <form className="rm-access-form" onSubmit={event => { event.preventDefault(); void enter() }}>
      <label>{admin ? 'Ключ администратора' : 'Ключ доступа'}
        <input type="password" value={key} onChange={event => setKey(event.target.value)}
          autoComplete="current-password" maxLength={256} required />
      </label>
      {admin && available === false && <p className="rm-meta">Ключ администратора ещё не задан на сервере.</p>}
      {error && <p role="alert">{error}</p>}
      <button className="rm-primary" type="submit" disabled={busy || admin && available === false}>Войти</button>
      {!admin && <button className="rm-secondary" type="button" disabled={busy} onClick={() => void enter(true)}>Демо</button>}
    </form>
    <a className="rm-access-link" href={admin ? '#events' : '#admin'}>{admin ? 'К входу сотрудников' : 'Вход администратора'}</a>
  </AccessFrame>
}

function AdminPanel({ exit }: { exit: () => void }) {
  const [keys, setKeys] = useState<AccessKey[]>([])
  const [pending, setPending] = useState(true)
  const [label, setLabel] = useState('')
  const [issued, setIssued] = useState<Pick<IssuedKey, 'id' | 'key'> | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState('')

  useEffect(() => {
    const request = new AbortController()
    void api<AccessKey[]>(`${accessApi}/keys`, { signal: request.signal }).then(setKeys).catch(failure => {
      if (!request.signal.aborted) setError(errorText(failure))
    }).finally(() => { if (!request.signal.aborted) setPending(false) })
    return () => request.abort()
  }, [])

  async function issue(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setCopied('')
    try {
      const { key, ...record } = await api<IssuedKey>(`${accessApi}/keys`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ label }),
      })
      setKeys(current => [record, ...current])
      setIssued({ id: record.id, key })
      setLabel('')
    } catch (failure) {
      setError(errorText(failure))
    } finally { setBusy(false) }
  }

  async function revoke(id: string) {
    setBusy(true)
    setError('')
    try {
      await api(`${accessApi}/keys/${encodeURIComponent(id)}`, { method: 'DELETE' })
      setKeys(current => current.map(item => item.id === id ? { ...item, revoked_at: Date.now() / 1000 } : item))
      setIssued(current => current?.id === id ? null : current)
    } catch (failure) {
      setError(errorText(failure))
    } finally { setBusy(false) }
  }

  async function copy() {
    if (!issued) return
    try {
      await navigator.clipboard.writeText(issued.key)
      setCopied('Ключ скопирован.')
    } catch { setCopied('Выделите ключ и скопируйте его вручную.') }
  }

  return <div id="radar-manager" className="rm-admin">
    <main className="rm-main rm-admin-main">
      <header className="rm-admin-header"><Brand />
        <div className="rm-inline"><a className="rm-secondary" href="#events">Открыть Радар</a>
          <button className="rm-secondary" type="button" onClick={exit}>Выйти</button></div>
      </header>
      <h1>Ключи доступа</h1>
      <section className="rm-panel rm-admin-panel" aria-labelledby="issue-title">
        <h2 id="issue-title">Выдать ключ</h2>
        <form className="rm-admin-form" onSubmit={event => void issue(event)}>
          <label>Имя сотрудника или назначение<input value={label} onChange={event => setLabel(event.target.value)}
            required maxLength={80} /></label>
          <button type="submit" className="rm-primary" disabled={busy || pending || !label.trim()}>Выдать ключ</button>
        </form>
        {issued && <div className="rm-admin-issued">
          <label>Новый ключ<input value={issued.key} readOnly onFocus={event => event.currentTarget.select()} /></label>
          <p className="rm-meta">Скопируйте ключ и передайте сотруднику. Полный ключ показывается один раз.</p>
          <button type="button" className="rm-secondary" onClick={() => void copy()}>Скопировать ключ</button>
          {copied && <p role="status" className="rm-meta">{copied}</p>}
        </div>}
        {error && <p role="alert">{error}</p>}
      </section>
      <section className="rm-panel rm-admin-panel" aria-labelledby="keys-title">
        <h2 id="keys-title">Выданные ключи</h2>
        {pending ? <p role="status">Загружаем ключи…</p> : keys.length ? <ul className="rm-admin-keys">
          {keys.map(item => <li key={item.id}>
            <div><strong>{item.label}</strong><p className="rm-meta">{
              new Date(item.created_at * 1000).toLocaleDateString('ru-RU', { timeZone: 'Europe/Moscow' })
            } · {item.revoked_at ? 'Отозван' : 'Активен'}</p></div>
            {!item.revoked_at && <button type="button" className="rm-secondary" disabled={busy}
              aria-label={`Отозвать ключ ${item.label}`} onClick={() => void revoke(item.id)}>Отозвать</button>}
          </li>)}
        </ul> : <p>Ключей ещё нет.</p>}
      </section>
    </main>
  </div>
}

export function Access({ children }: { children: (session: SignedIn, exit: () => void) => ReactNode }) {
  const [session, setSession] = useState<Session | null>(null)
  const [error, setError] = useState('')
  const [admin, setAdmin] = useState(() => window.location.hash === '#admin')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const request = new AbortController()
    const read = () => {
      setError('')
      void api<Session>(`${accessApi}/session`, { signal: request.signal }).then(setSession).catch(reason => {
        if (!request.signal.aborted) setError(errorText(reason))
      })
    }
    const route = () => setAdmin(window.location.hash === '#admin')
    window.addEventListener('hashchange', route)
    window.addEventListener('radar:session-expired', read)
    read()
    return () => {
      request.abort()
      window.removeEventListener('hashchange', route)
      window.removeEventListener('radar:session-expired', read)
    }
  }, [retry])

  function onLogin(next: SignedIn) {
    if (next.role === 'admin') window.location.hash = '#admin'
    if (next.role === 'demo') window.location.hash = '#events'
    setSession(next)
  }

  function exit() {
    void api<Session>(`${accessApi}/logout`, { method: 'POST' }).then(next => {
      window.location.hash = '#events'
      setSession(next)
    }).catch(reason => setError(errorText(reason)))
  }

  if (error || !session) return <AccessFrame>
    {error ? <><p role="alert">{error}</p><button className="rm-secondary" type="button"
      onClick={() => setRetry(value => value + 1)}>Повторить</button></> : <p role="status">Проверяем доступ…</p>}
  </AccessFrame>
  if (session.role === 'anonymous') return <SignIn key={String(admin)} admin={admin} available={session.admin_available} onLogin={onLogin} />
  if (session.role === 'admin' && admin) return <AdminPanel exit={exit} />
  return children(session, exit)
}
