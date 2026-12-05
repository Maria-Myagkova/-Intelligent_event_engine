import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'
import { Radar } from './Radar'

const types: Record<string, string> = {
  contract_signed: 'Новый контракт', business_expansion: 'Расширение бизнеса', tax_debt: 'Налоговая задолженность',
  court_claim: 'Судебное дело', foreign_trade: 'Внешняя торговля', company_registered: 'Регистрация компании',
  support_program: 'Программа поддержки', hiring_growth: 'Рост найма',
  tender_awarded: 'Победа в закупке', contract_cancelled: 'Расторжение договора', sales_channel: 'Новый канал сбыта',
  capital_change: 'Изменение капитала или структуры', enforcement: 'Взыскание', insolvency: 'Сведения о банкротстве',
  funding_raised: 'Привлечено финансирование', grant_awarded: 'Присуждён грант', business_closure: 'Закрытие объектов', industry_change: 'Изменение рынка', other_business_event: 'Другой факт бизнеса',
}
const statuses: Record<string, string> = { queued: 'В очереди', processing: 'Извлекаем события', done: 'Обработан', needs_review: 'Нужна проверка', failed: 'Ошибка обработки' }
const roles: Record<string, string> = { supplier: 'Поставщик', customer: 'Заказчик', debtor: 'Должник', claimant: 'Истец', defendant: 'Ответчик', company: 'Компания', program: 'Программа', industry: 'Отрасль', unknown: 'Роль не определена' }
const fieldNames: Record<string, string> = { event_type: 'Событие', subject: 'Компания', inn: 'ИНН', stage: 'Стадия', event_date: 'Дата события', amount: 'Сумма', currency: 'Валюта', advance_percent: 'Аванс, %', payment_days: 'Оплата, дней', contract_number: 'Номер контракта', source_as_of: 'Состояние данных на дату' }
type Fact = { value: string; quote: string } | null
type EventDetail = { kind: string; value: string; quote: string }
Object.assign(fieldNames, {
  address: 'Адрес', region: 'Регион', industry: 'Отрасль', okved: 'ОКВЭД', country: 'Страна',
  counterparty: 'Контрагент', parent_company: 'Материнская компания', project: 'Проект',
  program_name: 'Название программы', eligibility: 'Критерии участия', application_period: 'Срок подачи',
  payment_terms: 'Условия оплаты', case_number: 'Номер дела', hiring_change: 'Изменение найма',
  capital_change: 'Изменение капитала', trade_direction: 'Направление ВЭД', amount_basis: 'Назначение суммы',
  event_time_reference: 'Период по источнику',
})
type RadarEvent = {
  id: string; document_id: string; event_type: string; inn: string | null; company_name: string;
  modality: string; verification: string; issues: string[]; observed_at: string;
  source_url: string | null; published_at: string | null; published_at_precision: string | null;
  facts: Record<string, Fact | string | EventDetail[]>; evidence: { field: string; quote: string; start: number; end: number }[];
}
type Doc = { id: string; title: string; status: string; error: string | null; retry_at?: string | null; observed_at: string; source_url: string | null; text?: string; processing_meta: { current_chunk?: number; elapsed_seconds?: number; model?: string; input_tokens?: number; output_tokens?: number; chunks_total?: number; chunk_errors?: { error: string }[] } }
type System = { registry_connected: boolean; registry: { as_of: string; companies: number; scope: string } | null; llm: { available: boolean; model: string; provider: string }; stats: { documents: number; events: number; queued: number; unread_notifications: number } }
type Notice = { id: string; created_at: string; state: string; read_at: string | null; payload: { title: string; events_count: number; status: string } }
async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options)
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Ошибка API (${response.status})`)
  }
  return response.json()
}
const time = (value: string) => new Date(value).toLocaleString('ru-RU', { timeZone: 'Europe/Moscow', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
const publicationDate = (event: RadarEvent) => {
  if (!event.published_at) return ''
  return event.published_at_precision === 'day'
    ? new Date(event.published_at).toLocaleDateString('ru-RU', { timeZone: 'Europe/Moscow', day: 'numeric', month: 'long', year: 'numeric' })
    : time(event.published_at)
}
function downloadEvent(event: RadarEvent) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(event, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a'); link.href = url; link.download = `radar-event-${event.id}.json`; link.click(); URL.revokeObjectURL(url)
}
const factValue = (event: RadarEvent, name: string) => {
  const value = event.facts[name]
  return value && typeof value !== 'string' && !Array.isArray(value) ? value.value : null
}

function App() {
  const [view, setView] = useState<'radar' | 'events' | 'documents' | 'notifications'>('radar')
  const [notices, setNotices] = useState<Notice[]>([])
  const [modality, setModality] = useState('')
  const [documentFilter, setDocumentFilter] = useState('')
  const [feedbackCategory, setFeedbackCategory] = useState('useful')
  const [feedbackComment, setFeedbackComment] = useState('')
  const [feedbackMessage, setFeedbackMessage] = useState('')
  const [events, setEvents] = useState<RadarEvent[]>([])
  const [docs, setDocs] = useState<Doc[]>([])
  const [system, setSystem] = useState<System | null>(null)
  const [selected, setSelected] = useState<RadarEvent | null>(null)
  const [source, setSource] = useState<Doc | null>(null)
  const [filter, setFilter] = useState('')
  const [innFilter, setInnFilter] = useState('')
  const [page, setPage] = useState(0)
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [uploadOpen, setUploadOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [inputMode, setInputMode] = useState<'file' | 'text'>('file')
  const [file, setFile] = useState<File | null>(null)
  const [inputText, setInputText] = useState('')
  const [title, setTitle] = useState('')
  const [url, setUrl] = useState('')

  async function refresh(signal?: AbortSignal) {
    try {
      const query = new URLSearchParams({ limit: '30', offset: String(page * 30) })
      if (filter) query.set('event_type', filter)
      if (modality) query.set('modality', modality)
      if (documentFilter) query.set('document_id', documentFilter)
      if (innFilter) query.set('inn', innFilter)
      const [e, d, s, n] = await Promise.all([
        api<{ items: RadarEvent[]; total: number }>(`/api/v1/events?${query}`, { signal }),
        api<Doc[]>('/api/v1/documents', { signal }), api<System>('/api/v1/system', { signal }),
        api<Notice[]>('/api/v1/notifications', { signal }),
      ])
      if (signal?.aborted) return
      setEvents(e.items); setTotal(e.total); setDocs(d); setSystem(s); setNotices(n); setError('')
    } catch (e) { if (!signal?.aborted) setError(e instanceof Error ? e.message : 'Backend недоступен') }
    finally { if (!signal?.aborted) setLoading(false) }
  }
  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
    const timer = setInterval(() => void refresh(controller.signal), 4000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [filter, innFilter, page, modality, documentFilter])
  useEffect(() => {
    setSource(null); setFeedbackMessage(''); setFeedbackComment('')
    if (!selected) return
    const controller = new AbortController()
    api<Doc>(`/api/v1/documents/${selected.document_id}`, { signal: controller.signal }).then(setSource).catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [selected?.id])
  useEffect(() => {
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy) { setSelected(null); setUploadOpen(false) } }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [busy])

  async function upload(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setMessage('')
    try {
      let result: { duplicate: boolean }
      if (inputMode === 'file') {
        if (!file) throw new Error('Выберите файл')
        const form = new FormData(); form.append('file', file); form.append('source_url', url)
        result = await api('/api/v1/documents/upload', { method: 'POST', body: form })
      } else {
        result = await api('/api/v1/documents', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, text: inputText, source_url: url || null }) })
      }
      setUploadOpen(false); setView('documents'); setMessage(result.duplicate ? 'Этот текст уже загружен. Открыта существующая очередь.' : 'Документ в очереди. События появятся после обработки моделью.')
      setInputText(''); setTitle(''); setFile(null); setUrl(''); await refresh()
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Не удалось загрузить документ') }
    finally { setBusy(false) }
  }
  async function retry(id: string) {
    try { await api(`/api/v1/documents/${id}/retry`, { method: 'POST' }); await refresh() }
    catch (e) { setError(e instanceof Error ? e.message : 'Ошибка повтора') }
  }

  return <div className="layout">
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="ПСБ Радар"><span className="brand-icon">◔</span><span>ПСБ <strong>Радар</strong></span></a>
      <div className="workspace-label">РАБОЧЕЕ ПРОСТРАНСТВО</div>
      <nav aria-label="Основная навигация"><button className={view === 'radar' ? 'nav-item active' : 'nav-item'} onClick={() => setView('radar')}>Радар событий</button>
        <button className={view === 'events' ? 'nav-item active' : 'nav-item'} onClick={() => setView('events')}><span>◎</span> Ответы модели <small>{system?.stats.events ?? '—'}</small></button>
        <button className={view === 'documents' ? 'nav-item active' : 'nav-item'} onClick={() => setView('documents')}><span>▤</span> Документы <small>{system?.stats.documents ?? '—'}</small></button>
        <button className={view === 'notifications' ? 'nav-item active' : 'nav-item'} onClick={() => setView('notifications')}><span>◉</span> Уведомления <small>{system?.stats.unread_notifications ?? 0}</small></button>
      </nav>
      <div className="sidebar-note"><span className="eyebrow">МОДУЛЬ ИЗВЛЕЧЕНИЯ</span><p>Из документа —<br/>в проверяемое событие</p><small>{system?.llm.provider === 'openai_compatible' ? 'API МАИ · v0.2' : 'Ollama · v0.2'}</small></div>
      <div className="model-status"><i className={system?.llm.available ? 'online' : ''}/><div><b>{system?.llm.model ?? 'Модель'}</b><small>{system?.llm.available ? 'Модель доступна' : 'Модель недоступна'}</small></div></div>
    </aside>
    <main>
      <header className="topbar"><span>Мониторинг бизнеса <span className="muted">/ {view === 'radar' ? 'Радар' : view === 'events' ? 'События' : view === 'notifications' ? 'Уведомления' : 'Документы'}</span></span><span className="local-label">Локальный прототип</span></header>
      <div className="content">
        <div className="page-heading"><div><div className="eyebrow">ПСБ РАДАР</div><h1>{view === 'radar' ? 'Радар событий' : view === 'events' ? 'События компаний' : view === 'notifications' ? 'Уведомления об обработке' : 'Документы и обработка'}</h1><p>{view === 'radar' ? 'Автоматический сбор, проверка компании и доказательства события.' : view === 'events' ? 'Факты из документов, которые можно проверить по первоисточнику.' : view === 'notifications' ? 'Результаты обработки документов и статусы доставки тестовому получателю.' : 'Загружайте материалы и следите за извлечением событий.'}</p></div><button className="primary" onClick={() => { setMessage(''); setUploadOpen(true) }}>＋ Загрузить документ</button></div>
        {error && <div className="notice error" role="alert">{error}. Проверьте запуск API и PostgreSQL. <button onClick={() => void refresh()}>Повторить</button></div>}
        {message && !uploadOpen && <div className="notice" role="status">{message}</div>}
        <section className="stats" aria-label="Показатели обработки"><div><span>Документов загружено</span><strong>{system?.stats.documents ?? '—'}</strong><small>В локальном хранилище</small></div><div><span>Событий извлечено</span><strong>{system?.stats.events ?? '—'}</strong><small>Кандидаты с цитатами</small></div><div><span>В обработке и очереди</span><strong>{system?.stats.queued ?? '—'}</strong><small>Один запрос к модели за раз</small></div></section>
        <div className="notice subtle"><span>ⓘ</span> {system?.registry ? `Реестр МСП: ${system.registry.companies} компаний, ${system.registry.scope === 'sample' ? 'ограниченная выборка' : 'полный срез'} на ${system.registry.as_of}. Совпадение в реестре не подтверждает событие. Продуктовые правила ещё не подключены.` : 'Реестр МСП ещё не загружен. События требуют проверки; продуктовые рекомендации ещё не формируются.'}</div>
        {view === 'radar' ? <Radar/> : view === 'events' ? <section className="panel">
          <div className="panel-toolbar"><h2>Лента событий <span className="count">{total}</span></h2>{documentFilter && <button className="secondary" onClick={() => { setDocumentFilter(''); setPage(0) }}>Все документы</button>}<div className="filters"><select aria-label="Факт или план" value={modality} onChange={e => { setModality(e.target.value); setPage(0) }}><option value="">Факты и планы</option><option value="fact">Факты в документе</option><option value="plan">Планы</option><option value="hypothesis">Предположения</option></select><input aria-label="Фильтр по ИНН" placeholder="ИНН компании" value={innFilter} maxLength={12} onChange={e => { setInnFilter(e.target.value.replace(/\D/g, '')); setPage(0) }}/><select aria-label="Тип события" value={filter} onChange={e => { setFilter(e.target.value); setPage(0) }}><option value="">Все типы событий</option>{Object.entries(types).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></div></div>
          {loading ? <div className="empty">Загружаем события…</div> : events.length === 0 ? <div className="empty"><div className="empty-icon">◎</div><h3>{filter || innFilter || documentFilter ? 'По этим фильтрам событий нет' : 'Здесь появятся события компаний'}</h3><p>Загрузите договор, публикацию или сведения о компании.<br/>Модель извлечёт факты и сохранит подтверждающие фрагменты.</p><button className="secondary" onClick={() => setUploadOpen(true)}>Загрузить первый документ</button></div> : <div className="event-list">{events.map(event => <button className="event-row" key={event.id} onClick={() => setSelected(event)}><div className={'event-symbol ' + (['tax_debt', 'court_claim'].includes(event.event_type) ? 'risk' : '')}>{['tax_debt', 'court_claim'].includes(event.event_type) ? '!' : '◎'}</div><div className="event-main"><span className="type-label">{types[event.event_type]}</span><h3>{event.company_name}</h3><p>{event.inn ? `ИНН ${event.inn}` : 'ИНН не определён'} <span>·</span> {roles[String(event.facts.subject_role)] ?? 'Компания'}</p></div><div className="event-meta"><span className="badge">На проверке</span><small>{event.modality === 'plan' ? 'План' : event.modality === 'hypothesis' ? 'Предположение' : 'Факт в документе'} · {time(event.observed_at)}</small><small>{event.evidence.length} подтверждающих фрагментов</small></div></button>)}</div>}
          {total > 30 && <div className="pagination"><button disabled={page === 0} onClick={() => setPage(page - 1)}>Назад</button><span>Страница {page + 1} из {Math.ceil(total / 30)}</span><button disabled={(page + 1) * 30 >= total} onClick={() => setPage(page + 1)}>Далее</button></div>}
        </section> : view === 'notifications' ? <section className="panel"><div className="panel-toolbar"><h2>Результаты обработки</h2></div>{notices.length === 0 ? <div className="empty">Пока нет уведомлений</div> : notices.map(n => <div className="document-row" key={n.id}><div className="doc-title"><h3>{n.payload.title}</h3><small>{time(n.created_at)} · Извлечено событий: {n.payload.events_count}</small><small>{n.state === 'delivered' ? 'Доставлено тестовому webhook' : n.state === 'failed' ? 'Ошибка доставки webhook' : n.state === 'in_app' ? 'Внутри приложения' : 'Ожидает доставки'}</small></div>{!n.read_at && <button className="secondary" onClick={async () => { try { await api(`/api/v1/notifications/${n.id}/read`, { method: 'POST' }); await refresh() } catch { setError('Не удалось отметить уведомление') } }}>Прочитано</button>}</div>)}</section> : <section className="panel"><div className="panel-toolbar"><h2>Последние документы</h2><small>Статусы обновляются автоматически</small></div>{loading ? <div className="empty">Загружаем документы…</div> : docs.length === 0 ? <div className="empty"><div className="empty-icon">▤</div><h3>Документов пока нет</h3><p>Поддерживаются TXT, DOCX, PDF, HTML, JSON, XML до 10 МБ.</p><button className="secondary" onClick={() => setUploadOpen(true)}>Загрузить документ</button></div> : docs.map(doc => <div className="document-row" key={doc.id}><div className="doc-title"><h3>{doc.title}</h3><small>{time(doc.observed_at)} · {doc.source_url ? 'Ссылка на источник сохранена' : 'Ручная загрузка'}</small>{doc.error && <p className="error-text">{doc.error}</p>}{doc.status === "queued" && doc.retry_at && <small>Следующая попытка: {time(doc.retry_at)}</small>}{doc.processing_meta.elapsed_seconds != null && <small>Обработка: {doc.processing_meta.elapsed_seconds} сек. · {doc.processing_meta.model ?? '—'} · Токены: {doc.processing_meta.input_tokens ?? '—'} вход / {doc.processing_meta.output_tokens ?? '—'} выход</small>}</div><span className={'badge ' + (doc.status === 'done' ? 'success' : '')}>{statuses[doc.status]}{doc.status === 'processing' && doc.processing_meta.current_chunk ? ` · ${doc.processing_meta.current_chunk}/${doc.processing_meta.chunks_total ?? '?'}` : ''}</span>{doc.status === 'done' && <button className="secondary" onClick={() => { setDocumentFilter(doc.id); setPage(0); setView('events') }}>События</button>}{['failed', 'needs_review'].includes(doc.status) && <button className="secondary" onClick={() => void retry(doc.id)}>Повторить</button>}</div>)}</section>}
        <footer>ПСБ Радар · Рабочее место проверки событий <span>Время — Москва</span></footer>
      </div>
    </main>
    {uploadOpen && <div className="overlay" onClick={() => { if (!busy) setUploadOpen(false) }}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="upload-title" onClick={e => e.stopPropagation()}><button className="close" aria-label="Закрыть загрузку" disabled={busy} onClick={() => setUploadOpen(false)}>×</button><div className="eyebrow">НОВЫЙ ДОКУМЕНТ</div><h2 id="upload-title">Извлечь события</h2><p className="muted">Загрузите исходный материал. Анализ выполнит выбранная модель. Текст будет отправлен настроенному серверу обработки.</p><div className="tabs"><button type="button" className={inputMode === 'file' ? 'selected' : ''} onClick={() => setInputMode('file')}>Файл</button><button type="button" className={inputMode === 'text' ? 'selected' : ''} onClick={() => setInputMode('text')}>Вставить текст</button></div><form onSubmit={upload}>{inputMode === 'file' ? <label className="file-input">Документ<input type="file" accept=".txt,.docx,.pdf,.html,.htm,.json,.xml" required onChange={e => setFile(e.target.files?.[0] ?? null)}/><small>TXT, DOCX, PDF, HTML, JSON, XML (UTF-8) · до 10 МБ · без OCR</small></label> : <><label>Название<input autoFocus required maxLength={250} value={title} onChange={e => setTitle(e.target.value)} placeholder="Например, публикация о новом производстве"/></label><label>Текст документа<textarea required minLength={20} maxLength={200000} rows={8} value={inputText} onChange={e => setInputText(e.target.value)}/></label></>}<label>Ссылка на источник <small>необязательно</small><input type="url" value={url} onChange={e => setUrl(e.target.value)} placeholder="https://…"/></label>{message && <p className="error-text" role="alert">{message}</p>}<button className="primary full" disabled={busy}>{busy ? 'Сохраняем документ…' : 'Отправить на обработку'}</button><small className="muted">Обработка продолжается в фоне. Это ручная загрузка, а не автоматический сбор источников.</small></form></section></div>}
    {selected && <div className="overlay drawer-overlay" onClick={() => setSelected(null)}><section className="drawer" role="dialog" aria-modal="true" aria-labelledby="event-title" onClick={e => e.stopPropagation()}><button className="close" aria-label="Закрыть событие" onClick={() => setSelected(null)}>×</button><div className="eyebrow">ДОКАЗАТЕЛЬСТВА СОБЫТИЯ</div><h2 id="event-title">{types[selected.event_type]}</h2><h3>{selected.company_name}</h3><p className="muted">{roles[String(selected.facts.subject_role)]}{selected.inn ? ` · ИНН ${selected.inn}` : !['program', 'industry'].includes(String(selected.facts.subject_role)) ? ' · ИНН не определён' : ''}</p><span className="badge">Требует проверки</span><div className="notice">{selected.issues.map(issue => <p key={issue}>{issue}</p>)}</div><h3>Извлечённые факты</h3><dl className="facts">{['stage', 'contract_number', 'event_date', 'source_as_of', 'amount', 'currency', 'advance_percent', 'payment_days'].map(name => <div key={name}><dt>{fieldNames[name]}</dt><dd>{factValue(selected, name) ?? 'Не указано'}</dd></div>)}{Array.isArray(selected.facts.details) && selected.facts.details.map((detail, i) => <div key={i}><dt>{fieldNames[detail.kind]}</dt><dd>{detail.value}</dd></div>)}</dl><h3>Фрагменты из документа</h3>{selected.evidence.map((ev, i) => <div className="evidence" key={i}><div><b>{fieldNames[ev.field] ?? ev.field}</b><small>Символы {ev.start}–{ev.end}</small></div><blockquote>{ev.quote}</blockquote></div>)}{source && <div className="source"><h3>Первоисточник</h3><p>{source.title}</p>{selected.published_at && <p className="muted">Дата публикации: {publicationDate(selected)}</p>}{(selected.source_url ?? source.source_url) && <a href={selected.source_url ?? source.source_url ?? undefined} target="_blank" rel="noreferrer">Открыть источник</a>}<details><summary>Нормализованный текст</summary><pre>{source.text}</pre></details></div>}<section className="feedback-form"><h3>Обратная связь</h3><label>Оценка события<select aria-label="Оценка события" value={feedbackCategory} onChange={e => setFeedbackCategory(e.target.value)}><option value="useful">Полезно</option><option value="wrong_company">Неверная компания</option><option value="wrong_event">Неверное событие</option><option value="outdated">Устарело</option><option value="need_not_confirmed">Потребность не подтвердилась</option></select></label><label>Комментарий<textarea aria-label="Комментарий к событию" rows={3} maxLength={2000} value={feedbackComment} onChange={e => setFeedbackComment(e.target.value)}/></label><button className="secondary" onClick={async () => { try { await api(`/api/v1/events/${selected.id}/feedback`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({category: feedbackCategory, comment: feedbackComment}) }); setFeedbackMessage('Оценка сохранена. Исходные факты не изменены.') } catch { setFeedbackMessage('Не удалось сохранить оценку') } }}>Сохранить оценку</button><p role="status">{feedbackMessage}</p></section><button className="secondary" onClick={() => downloadEvent(selected)}>Скачать JSON события</button><details><summary>JSON для интеграции</summary><pre>{JSON.stringify(selected, null, 2)}</pre></details></section></div>}
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
