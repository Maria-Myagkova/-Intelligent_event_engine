import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, sourceUrl } from './api'
import { Badge } from './Radar'
import { PublicationMl } from './MlResults'
import {
  actionFor, actionHeading, actionKindLabels, activityDate, eventName, formatDay, formatStamp, isNews,
  laneLabels, loadEvent, loadNews, newsLink, newsTopic, radarLink,
} from './radarData'
import type { EventCard, ManagerAction, Proof } from './radarData'
import type { CompletedWork, EventWork } from './eventWork'

function SourceLink({ url, label = 'Открыть источник' }: { url?: string | null; label?: string }) {
  const href = sourceUrl(url)
  return href && <a href={href} target="_blank" rel="noopener noreferrer">{label} ↗</a>
}

function ProofItem({ proof, sourcePage }: { proof: Proof; sourcePage?: string | null }) {
  return <div>
    <blockquote>{proof.quote}</blockquote>
    {proof.locator && <p className="rm-meta">{proof.locator.xml_file} · запись {proof.locator.record_id}</p>}
    {proof.url !== sourcePage && <SourceLink url={proof.url} />}
    <SourceLink url={proof.release_url} label="Скачать выпуск ФНС (ZIP)" />
  </div>
}

type Fact = EventCard['display_facts'][number]

function isMetric({ label, value }: Fact) {
  const identifier = /(?:^|\s)(?:номер|код|идентификатор|инн|огрн|оквэд|дата|период)(?:\s|$)/iu
  const quantity = /^[+−-]?\d+(?:\s\d{3})*(?:[.,]\d+)?(?:\s*(?:₽|%|руб\.?|RUB|USD|EUR|[$€]|дн\.?|день|дня|дней))?$/iu
  return !identifier.test(label.trim()) && (typeof value === 'number' || quantity.test(value.trim()))
}

function FactTiles({ tiles, className = '' }: { tiles: (Fact & { metric: boolean })[]; className?: string }) {
  return <dl className={`rm-source-facts ${className}`}>
    {tiles.map(({ label, value, metric }) => (
      <div className="rm-fact" data-metric={metric} key={label}>
        <dt>{label}</dt>
        <dd>{value}</dd>
      </div>
    ))}
  </dl>
}

function SourceFacts({ facts }: { facts: Fact[] }) {
  const tiles = facts.map(fact => ({ ...fact, metric: isMetric(fact) }))
    .sort((a, b) => Number(b.metric) - Number(a.metric))
  return <details open={facts.length <= 4}>
    <summary>Сведения из источника</summary>
    <FactTiles tiles={tiles} />
  </details>
}

function ShareDialog({ event, action }: {
  event: EventCard
  action: ManagerAction | null
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const summaryField = useRef<HTMLTextAreaElement>(null)
  const linkField = useRef<HTMLInputElement>(null)
  const [message, setMessage] = useState('')
  const link = new URL(isNews(event) ? newsLink(event.id) : radarLink('events', event.id), window.location.href).href
  const note = [
    (!isNews(event) || event.inn) && `${event.subject}${event.inn ? ' · ИНН ' + event.inn : ''}`,
    eventName(event),
    action && [`${actionKindLabels[action.kind]}. ${actionHeading(action)}`, action.products[0]?.condition, action.next, `${action.importance} важность. ${action.urgency}.`,
      event.trigger_id && `${event.trigger_id} — ${action.rule.name}`].filter(Boolean).join('\n'),
    event.description,
    [event.source.name, event.source.published_at && formatStamp(event.source.published_at), sourceUrl(event.source.url)].filter(Boolean).join(' · '),
    link,
  ].filter(Boolean).join('\n\n')

  async function copy(field: HTMLInputElement | HTMLTextAreaElement | null, label: string) {
    if (!field) return
    try {
      await navigator.clipboard.writeText(field.value)
      setMessage(label)
    } catch {
      field.focus()
      field.select()
      setMessage('Текст выделен для копирования.')
    }
  }

  return <>
    <button className="rm-secondary" type="button" onClick={() => { setMessage(''); dialog.current?.showModal() }}>Поделиться</button>
    <dialog className="rm-dialog" ref={dialog} aria-labelledby="share-title">
      <div className="rm-toolbar">
        <h2 id="share-title">Поделиться карточкой</h2>
        <button type="button" className="rm-secondary rm-close" aria-label="Закрыть" onClick={() => dialog.current?.close()}>×</button>
      </div>
      <div className="rm-share-body">
        <label>Ссылка на карточку<input ref={linkField} value={link} readOnly /></label>
        <label>Сводка для коллеги<textarea ref={summaryField} rows={8} value={note} readOnly /></label>
        <div className="rm-inline">
          <button type="button" className="rm-primary" onClick={() => void copy(summaryField.current, 'Сводка скопирована.')}>Скопировать сводку</button>
          <button type="button" className="rm-secondary" onClick={() => void copy(linkField.current, 'Ссылка скопирована.')}>Скопировать ссылку</button>
        </div>
        <p className="rm-meta" role="status">{message}</p>
      </div>
    </dialog>
  </>
}

function Sources({ event, action, refresh }: { event: EventCard; action: ManagerAction | null; refresh: () => void }) {
  const source = event.source
  const extraProofs = event.evidence?.filter(proof => proof.locator || proof.quote.trim() !== event.description.trim()) ?? []
  const extraRelease = source.release_url && !extraProofs.some(proof => proof.release_url === source.release_url)
    ? source.release_url : undefined
  const sourceLabel = source.release_url ? 'Открыть набор данных на сайте ФНС'
    : source.record_url ? 'Открыть реестр на сайте ФНС'
    : source.name.includes('ЕИС') ? 'Открыть запись в ЕИС' : 'Открыть публикацию'
  const company = event.identity.company
  const hasContext = Boolean(event.context?.length || event.identity.candidates?.length || event.identity.evidence.length || company)

  return <section className="rm-panel rm-case-proof" aria-labelledby="proof-title">
    <h2 id="proof-title">Откуда информация</h2>
    <h3>{event.source.name}</h3>
    <p className="rm-meta">
      {event.source.published_at
        ? `Публикация ${event.source.published_at_precision === 'day' ? formatDay(event.source.published_at) : formatStamp(event.source.published_at)}`
        : `Получено ${formatStamp(event.observed_at)}`}
      {event.source.source_as_of && ` · Данные на ${formatDay(event.source.source_as_of)}`}
      {event.period && event.period !== event.source.source_as_of && ` · Период события ${formatDay(event.period)}`}
    </p>
    {event.description && <blockquote>{event.description}</blockquote>}
    <SourceLink url={source.url} label={sourceLabel} />
    {source.record_url && event.inn && <p className="rm-meta">Для поиска в реестре используйте ИНН {event.inn}.</p>}
    {action && <div className="rm-proof-rules">
      <h3>{event.trigger_id ? 'Сработавший триггер' : 'Основание для рекомендации'}</h3>
      <ul><li>{event.trigger_id && <Badge>{event.trigger_id}</Badge>}<div>{action.rule.name}<p className="rm-meta">{action.why}</p></div></li></ul>
    </div>}
    {event.display_facts.length > 0 && <SourceFacts facts={event.display_facts} />}
    {(extraProofs.length > 0 || extraRelease) && <details>
      <summary>Подтверждающие фрагменты</summary>
      {extraProofs.map((proof, index) => <ProofItem key={index} proof={proof} sourcePage={source.url} />)}
      <SourceLink url={extraRelease} label="Скачать выпуск ФНС (ZIP)" />
    </details>}
    {(action || hasContext) && <details>
      <summary>Дополнительная проверка</summary>
      {action && <p>{action.rule.checks}</p>}
      {company && <div className="rm-company">
        <strong>{company.name}</strong>
        <p className="rm-meta">{[
          company.inn && `ИНН ${company.inn}`, company.category, company.okved_main && `ОКВЭД ${company.okved_main}`,
        ].filter(Boolean).join(' · ')}</p>
        <SourceLink url={company.source?.url} label="Найти компанию в реестре МСП" />
      </div>}
      {event.identity.candidates?.map(candidate => <p key={candidate.inn} className="rm-meta">{candidate.name} · ИНН {candidate.inn} · {candidate.region}</p>)}
      {event.identity.evidence.map((proof, index) => <ProofItem key={index} proof={proof} sourcePage={company?.source?.url} />)}
      {event.context?.map((item, index) => <div key={index} className="rm-company">
        <strong>{item.title}</strong>
        <p className="rm-meta">{[item.date && formatDay(item.date), item.value, item.currency].filter(Boolean).join(' · ')}</p>
        <SourceLink url={item.url} />
      </div>)}
    </details>}
    <CompanyHistory event={event} refresh={refresh} />
  </section>
}

type HistoryItem = NonNullable<EventCard['company_history']>[number]
const historyMetricOrder = ['Сумма на дату среза', 'Изменение', 'Доходы по записи', 'Расходы по записи',
  'Численность по записи', 'Размер по записи', 'Цена контракта', 'Начальная цена', 'Сумма штрафа по записи']
const historySummary: Record<string, string> = {
  tax_debt: 'Задолженность по данным ФНС на дату среза.',
  tax_debt_change: 'ФНС опубликовала увеличение суммы между двумя срезами.',
  tax_debt_decreased: 'ФНС опубликовала уменьшение суммы между двумя срезами.',
  tax_debt_appeared: 'В предыдущем выпуске ФНС запись по этому ИНН отсутствовала.',
  financial_snapshot: 'Годовые данные ФНС. Доходы по записи могут отличаться от выручки.',
  headcount_snapshot: 'Среднесписочная численность работников за отчётный период.',
}
const historyNumber = new Intl.NumberFormat('ru-RU')

function HistoryEntries({ rows }: { rows: HistoryItem[] }) {
  return <ul className="rm-company-history-items">{rows.map(item => {
    const facts = item.facts ?? []
    const preferred = historyMetricOrder.flatMap(label => facts.filter(fact => fact.label === label && isMetric(fact)))
    const numeric = (preferred.length ? preferred : facts.filter(isMetric)).slice(0, 2)
    const tiles = numeric.map(fact => ({
      ...fact,
      value: typeof fact.value === 'number'
        ? historyNumber.format(fact.value) + (fact.label === 'Численность по записи' ? ' чел.' : '')
        : fact.value,
      metric: true,
    }))
    const previous = facts.find(fact => fact.label === 'Предыдущий срез')
    const snapshot = item.type.startsWith('tax_debt') || item.type.endsWith('_snapshot')
    const occurrenceLabel = snapshot ? 'Данные на' : 'Дата события'
    if (tiles.length < 2 && previous) {
      tiles.push({ label: previous.label, value: formatDay(String(previous.value)), metric: false })
    } else if (tiles.length < 2 && item.occurred && item.occurred !== item.date) {
      tiles.push({ label: occurrenceLabel, value: formatDay(item.occurred), metric: false })
    }
    const description = item.excerpt || historySummary[item.type] || item.description || ''
    const summary = description.length > 210 ? `${description.slice(0, 208).replace(/\s+\S*$/, '')}…` : description
    return <li key={item.id}>
      <h3>{item.title}</h3>
      {tiles.length > 0 && <FactTiles tiles={tiles} className="rm-history-metrics" />}
      {summary && summary !== item.title && <p className="rm-history-summary">{summary}</p>}
      <div className="rm-history-footer">
        <p className="rm-meta">{item.source} · <time dateTime={item.date}>{formatDay(item.date)}</time>
          {item.stage === 'plan' ? ' · План' : item.stage === 'review' ? ' · Требует проверки' : ''}
          {item.role && ` · ${item.role}`}
          {item.occurred && item.occurred !== item.date && !tiles.some(tile => tile.label === occurrenceLabel)
            && ` · ${occurrenceLabel} ${formatDay(item.occurred)}`}
        </p>
        <SourceLink url={item.url} />
      </div>
    </li>
  })}</ul>
}

function CompanyHistory({ event, refresh }: { event: EventCard; refresh: () => void }) {
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const check = event.company_check
  const history = event.company_history ?? []
  const status = check?.status ?? 'idle'
  const checking = status === 'queued' || status === 'running'
  const messages = {
    idle: 'Показаны сведения, уже собранные Радаром.',
    queued: 'Проверка источников в очереди.',
    running: 'Проверяем источники компании…',
    ready: 'Источники проверены.',
    partial: 'Проверка завершена с частичным охватом.',
    error: 'Проверку завершить не удалось.',
  }
  const model = check?.report?.model
  const modelMessage = model === 'used' ? `DeepSeek добавил записей: ${check?.report?.findings ?? 0}.`
    : model === 'limited' ? 'DeepSeek временно ограничил запросы.'
    : model === 'unavailable' ? 'DeepSeek временно недоступен.'
    : model === 'disabled' ? 'DeepSeek не настроен.' : ''

  async function requestCheck() {
    setSending(true)
    setError('')
    try {
      await api(`/api/v1/radar/company-checks/${encodeURIComponent(event.id)}`, { method: 'POST' })
      refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Не удалось запустить проверку')
    } finally { setSending(false) }
  }

  return <details className="rm-company-history">
    <summary>История компании</summary>
    <div className="rm-history-content">
      {(check?.enabled || check?.status && check.status !== 'idle') && <div className="rm-history-controls">
        {check.enabled && <button type="button" className="rm-secondary" disabled={checking || sending}
          onClick={() => void requestCheck()}>Проверить свежие данные</button>}
        {check.status !== 'idle' && <p role="status" className="rm-meta">
          {messages[status]} {check.checked_at && ` ${formatStamp(check.checked_at)}.`} {modelMessage}
        </p>}
      </div>}
      {error && <p role="alert">{error}</p>}
      {check?.report?.message && <p>{check.report.message}</p>}
      {history.length > 0 ? <HistoryEntries rows={history.slice(0, 5)} /> : <p>{
        !event.inn ? 'Чтобы показать историю, нужен подтверждённый ИНН компании.'
          : event.company_history ? 'В базе пока нет других событий по этому ИНН за последний год.'
            : 'История для этого ИНН пока недоступна.'
      }</p>}
      {history.length > 5 && <details><summary>Ещё события ({history.length - 5})</summary><HistoryEntries rows={history.slice(5)} /></details>}
      {!!check?.report?.sources?.length && <details>
        <summary>Результаты проверки источников</summary>
        <ul>{check.report.sources.map((source, index) => <li key={`${source.name}:${index}`}>
          {source.name} · {source.status === 'ok' ? `Найдено ${source.found}`
            : source.status === 'limited' ? `Найдено ${source.found}, охват частичный` : 'Источник временно недоступен'}
        </li>)}</ul>
      </details>}
    </div>
  </details>
}

export function EventDetail({ onClose, ...detail }: Parameters<typeof EventDetailBody>[0] & { onClose: () => void }) {
  const drawer = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = drawer.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])

  function close() {
    drawer.current?.close()
    onClose()
  }

  return <dialog ref={drawer} className="rm-drawer" aria-labelledby="drawer-title"
    onCancel={event => {
      if (event.target !== event.currentTarget) return
      event.preventDefault()
      close()
    }}
    onClick={event => { if (event.target === event.currentTarget) close() }}>
    <header className="rm-drawer-head">
      <h2 id="drawer-title">{detail.id.startsWith('telegram:') ? 'Публикация' : 'Карточка события'}</h2>
      <button type="button" className="rm-secondary rm-close" aria-label="Закрыть карточку" onClick={close}>×</button>
    </header>
    <div className="rm-drawer-body"><EventDetailBody {...detail} /></div>
  </dialog>
}

function CompletionForm({ event, title, onComplete }: {
  event: EventCard
  title: string
  onComplete: (work: CompletedWork) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const field = useRef<HTMLTextAreaElement>(null)
  const [comment, setComment] = useState('')
  const [error, setError] = useState(false)

  function submit(eventSubmit: FormEvent) {
    eventSubmit.preventDefault()
    const outcome = comment.trim()
    if (!outcome) {
      setError(true)
      field.current?.focus()
      return
    }

    dialog.current?.close()
    onComplete({
      status: 'completed', subject: event.subject, title, comment: outcome, completedAt: new Date().toISOString(),
    })
  }

  return <>
    <button className="rm-secondary" type="button" onClick={() => dialog.current?.showModal()}>Завершить событие</button>
    <dialog className="rm-dialog" ref={dialog} aria-labelledby="completion-title">
      <header className="rm-toolbar">
        <h2 id="completion-title">Завершить событие</h2>
        <button type="button" className="rm-secondary rm-close" aria-label="Закрыть" onClick={() => dialog.current?.close()}>×</button>
      </header>
      <form className="rm-share-body rm-completion-form" onSubmit={submit} noValidate>
        <label>Итог работы <span className="rm-meta">Обязательное поле</span>
          <textarea ref={field} autoFocus required rows={4} maxLength={2000}
            placeholder="Например, договорились вернуться к предложению в январе"
            value={comment} aria-invalid={error} aria-describedby={error ? 'completion-error' : undefined}
            onChange={event => { setComment(event.target.value); setError(false) }} />
        </label>
        {error && <p id="completion-error" role="alert">Укажите, чем закончилась работа по событию.</p>}
        <div className="rm-inline">
          <button type="submit" className="rm-primary">Сохранить в историю</button>
          <button type="button" className="rm-secondary" onClick={() => dialog.current?.close()}>Отмена</button>
        </div>
      </form>
    </dialog>
  </>
}

function WorkOutcome({ work, onReopen }: { work: CompletedWork; onReopen: () => void }) {
  return <section className="rm-panel rm-case-outcome" aria-labelledby="outcome-title">
    <h2 id="outcome-title">Итог работы</h2>
    <time className="rm-meta" dateTime={work.completedAt}>{formatStamp(work.completedAt)}</time>
    <p>{work.comment}</p>
    <button className="rm-secondary" type="button" onClick={onReopen}>Вернуть в работу</button>
  </section>
}

function CompanyNews({ inn }: { inn: string }) {
  const [items, setItems] = useState<EventCard[]>([])

  useEffect(() => {
    const request = new AbortController()
    void loadNews({ inn }, 0, 3, request.signal).then(result => {
      if (!request.signal.aborted) setItems(result.items)
    }).catch(() => {
      if (!request.signal.aborted) setItems([])
    })
    return () => request.abort()
  }, [inn])

  if (!items.length) return null
  return <section className="rm-panel rm-case-proof rm-company-news" aria-labelledby="company-news-title">
    <h2 id="company-news-title">Новости компании</h2>
    <ul>
      {items.map(item => <li key={item.id}>
        <a href={newsLink(item.id, inn)}>{eventName(item)}</a>
        <div className="rm-meta">{item.source.name} · {formatDay(activityDate(item))}</div>
      </li>)}
    </ul>
    <a href={newsLink(undefined, inn)}>Все новости компании</a>
  </section>
}

function EventDetailBody({ id, work, onWorkChange }: {
  id: string
  work?: EventWork
  onWorkChange: (value: EventWork | null) => void
}) {
  const [event, setEvent] = useState<EventCard | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const active = work?.status === 'active'
  const completed = work?.status === 'completed'
  useEffect(() => {
    const request = new AbortController()
    setError('')
    void loadEvent(id, request.signal).then(result => {
      if (!request.signal.aborted) setEvent(result)
    }).catch(error => {
      if (!request.signal.aborted) setError(error instanceof Error ? error.message : 'Не удалось открыть карточку')
    })
    return () => request.abort()
  }, [id, attempt])
  const checkStatus = event?.company_check?.status
  useEffect(() => {
    if (checkStatus !== 'queued' && checkStatus !== 'running') return
    const timer = window.setTimeout(() => setAttempt(value => value + 1), 2500)
    return () => window.clearTimeout(timer)
  }, [attempt, checkStatus])

  if (!event) return <section className="rm-case">
    {completed && <WorkOutcome work={work} onReopen={() => onWorkChange({ status: 'active' })} />}
    <div className="rm-panel rm-empty">
      {error ? <div role="alert" className="rm-inline">{error}
        <button type="button" className="rm-secondary" onClick={() => setAttempt(attempt + 1)}>Повторить</button>
      </div> : <p role="status">Загружаем карточку…</p>}
    </div>
  </section>

  const action = actionFor(event)
  const title = eventName(event)
  const holder = event.inn && event.subject === `ИНН ${event.inn}`
    ? event.subject : [event.subject, event.inn && `ИНН ${event.inn}`].filter(Boolean).join(' · ')

  if (isNews(event)) return <section className="rm-case" aria-labelledby="case-title">
    <header className="rm-title rm-case-title">
      {newsTopic(event) && <div className="rm-pills"><Badge>{newsTopic(event)}</Badge></div>}
      <h2 id="case-title">{title}</h2>
      {event.inn && <p><a href={newsLink(undefined, event.inn)}>{holder}</a></p>}
    </header>
    <Sources event={event} action={null} refresh={() => setAttempt(value => value + 1)} />
    <div className="rm-inline">
      {event.inn && <a className="rm-secondary" href={radarLink('products', event.inn)}>Продукты по компании</a>}
      <ShareDialog event={event} action={null} />
    </div>
  </section>

  return <section className="rm-case" aria-labelledby="case-title">
    <header className="rm-title rm-case-title">
      <div className="rm-pills">
        {action ? <>
          <Badge tone={action.kind === 'risk' ? 'risk' : undefined}>{actionKindLabels[action.kind]}</Badge>
          <Badge tone={action.urgent ? 'warm' : undefined}>{action.urgency}</Badge>
          <Badge>{action.importance} важность</Badge>
        </> : <Badge tone={event.lane === 'review' ? 'warm' : undefined}>{laneLabels[event.lane]}</Badge>}
        <Badge tone={active || completed ? 'ok' : 'neutral'}>{completed ? 'Завершено' : active ? 'В работе' : 'Новое'}</Badge>
      </div>
      <h2 id="case-title">{title}</h2>
      <p>{holder}{event.modality === 'plan' ? ' · План' : event.modality === 'hypothesis' ? ' · Предположение' : ''}</p>
    </header>
    {completed && <WorkOutcome work={work} onReopen={() => onWorkChange({ status: 'active' })} />}
    <section className="rm-panel rm-case-action" aria-labelledby="action-title">
      <span className="rm-meta">{action?.kind === 'offer' ? 'Продукт к обсуждению'
        : action?.kind === 'hypothesis' ? 'Продукт при подтверждении потребности' : 'Следующий шаг'}</span>
      <h2 id="action-title">{action ? actionHeading(action)
        : event.lane === 'review' ? 'Уточнить событие и реквизиты'
          : event.lane === 'market' ? 'Оценить применимость публикации' : 'Предложение не сформировано'}</h2>
      {action
        ? !action.products.length && action.next.replace(/\.$/, '') !== actionHeading(action) && <p>{action.next}</p>
        : event.review_reasons.length > 0
          ? <ul className="rm-review-reasons">{event.review_reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
          : <p>{event.lane === 'market' ? 'Сверьте условия, отрасль и круг компаний, к которым относится публикация.'
            : 'В карточке недостаточно фактов о потребности в продукте.'}</p>}
      {action?.context_evidence && <SourceLink url={action.context_evidence.url}
        label={`Подтверждение финансирования · ${action.context_evidence.source}`} />}
      {action?.products.map(product => <div key={product.id} className="rm-product-suggestion">
        {product.name !== actionHeading(action) && <h3>{product.name}</h3>}
        <p>{product.reason}</p>
        {product.condition && <p><strong>Когда подходит</strong> {product.condition}</p>}
        <p className="rm-meta">{product.check}</p>
        <SourceLink url={product.url} label="Условия продукта ПСБ" />
      </div>)}
      <div className="rm-inline">
        {!completed && <button type="button" className={active ? 'rm-secondary' : 'rm-primary'}
          onClick={() => onWorkChange(active ? null : { status: 'active' })}>
          {active ? 'Вернуть в новые' : 'Взять в работу'}
        </button>}
        {!completed && <CompletionForm event={event} title={title} onComplete={onWorkChange} />}
        <ShareDialog event={event} action={action} />
        {event.inn && <a className="rm-secondary" href={radarLink('products', event.inn)}>Продукты по компании</a>}
      </div>
    </section>
    <PublicationMl event={event} />
    {event.inn && <CompanyNews key={event.inn} inn={event.inn} />}
    <Sources event={event} action={action} refresh={() => setAttempt(value => value + 1)} />
  </section>
}
