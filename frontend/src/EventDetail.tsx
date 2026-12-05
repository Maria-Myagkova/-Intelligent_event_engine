import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, sourceUrl } from './api'
import { Badge } from './Radar'
import { actionFor, eventName, formatDay, formatStamp, laneLabels, loadEvent, radarLink } from './radarData'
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

function SourceFacts({ facts }: { facts: EventCard['display_facts'] }) {
  const identifier = /^(?:номер|код|идентификатор|инн|огрн|оквэд|дата|период)(?:\s|$)/iu
  const quantity = /^[+−-]?\d+(?:\s\d{3})*(?:[.,]\d+)?(?:\s*(?:₽|%|руб\.?|RUB|USD|EUR|[$€]|дн\.?|день|дня|дней))?$/iu
  const tiles = facts.map(({ label, value }) => ({
    label,
    value,
    metric: !identifier.test(label.trim()) && (typeof value === 'number' || quantity.test(value.trim())),
  })).sort((a, b) => Number(b.metric) - Number(a.metric))

  return <details open={facts.length <= 4}>
    <summary>Сведения из источника</summary>
    <dl className="rm-source-facts">
      {tiles.map(({ label, value, metric }, index) => (
        <div className="rm-fact" data-metric={metric} key={index}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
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
  const link = new URL(radarLink('events', event.id), window.location.href).href
  const note = [
    `${event.subject}${event.inn ? ' · ИНН ' + event.inn : ''}`,
    eventName(event),
    action && `${action.rule.product}. ${action.next}\n${action.importance} важность. ${action.urgency}.\n${action.rule.id} — ${action.rule.name}`,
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

function Sources({ event, action }: { event: EventCard; action: ManagerAction | null }) {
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
      <h3>Сработавший триггер</h3>
      <ul><li><Badge>{action.rule.id}</Badge><div>{action.rule.name}<p className="rm-meta">{action.why}</p></div></li></ul>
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
  </section>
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

  function renderEntries(rows: typeof history) {
    return <ul className="rm-company-history-items">{rows.map(item => <li key={item.id}>
      <strong>{item.title}</strong>
      <p className="rm-meta">{item.source} · {formatDay(item.date)}
        {item.stage === 'plan' ? ' · План' : item.stage === 'review' ? ' · Требует проверки' : ''}
        {item.role && ` · ${item.role}`}
        {item.occurred && item.occurred !== item.date && ` · Событие ${formatDay(item.occurred)}`}
      </p>
      {item.excerpt && <blockquote>{item.excerpt}</blockquote>}
      <SourceLink url={item.url} />
    </li>)}</ul>
  }

  return <section className="rm-panel rm-company-history" aria-labelledby="company-history-title">
    <div className="rm-toolbar">
      <h2 id="company-history-title">История компании</h2>
      {check?.enabled && <button type="button" className="rm-secondary" disabled={checking || sending}
        onClick={() => void requestCheck()}>Проверить свежие данные</button>}
    </div>
    {event.company_history && <p role="status" className="rm-meta">
      {messages[status]} {check?.checked_at && ` ${formatStamp(check.checked_at)}.`} {modelMessage}
    </p>}
    {error && <p role="alert">{error}</p>}
    {check?.report?.message && <p>{check.report.message}</p>}
    {history.length > 0 ? renderEntries(history.slice(0, 5)) : <p>{
      !event.inn ? 'Чтобы показать историю, нужен подтверждённый ИНН компании.'
        : event.company_history ? 'В базе пока нет других событий по этому ИНН за последний год.'
          : 'История для этого ИНН пока недоступна.'
    }</p>}
    {history.length > 5 && <details><summary>Ещё события ({history.length - 5})</summary>{renderEntries(history.slice(5))}</details>}
    {!!check?.report?.sources?.length && <details>
      <summary>Результаты проверки источников</summary>
      <ul>{check.report.sources.map((source, index) => <li key={`${source.name}:${index}`}>
        {source.name} · {source.status === 'ok' ? `Найдено ${source.found}`
          : source.status === 'limited' ? `Найдено ${source.found}, охват частичный` : 'Источник временно недоступен'}
      </li>)}</ul>
    </details>}
  </section>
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
      <h2 id="drawer-title">Карточка события</h2>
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

  return <section className="rm-case" aria-labelledby="case-title">
    <header className="rm-title rm-case-title">
      <div className="rm-pills">
        {action ? <>
          <Badge tone={action.kind === 'risk' ? 'risk' : undefined}>{action.kind === 'risk' ? 'Риск' : 'Продукт'}</Badge>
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
      <span className="rm-meta">{action?.kind === 'offer' ? 'Что предложить' : 'Следующий шаг'}</span>
      <h2 id="action-title">{action?.kind === 'risk' ? 'Проверить риск компании'
        : action?.rule.product ?? (event.lane === 'review' ? 'Уточнить событие и реквизиты'
          : event.lane === 'market' ? 'Оценить применимость публикации' : 'Проверить основания для предложения')}</h2>
      {action
        ? <p>{action.next}</p>
        : event.review_reasons.length > 0
          ? <ul className="rm-review-reasons">{event.review_reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
          : <p>{event.lane === 'market' ? 'Сверьте условия, отрасль и круг компаний, к которым относится публикация.'
            : 'Откройте источник и проверьте, достаточно ли данных для продуктового правила.'}</p>}
      {action?.context_evidence && <SourceLink url={action.context_evidence.url}
        label={`Подтверждение финансирования · ${action.context_evidence.source}`} />}
      {action?.products.length ? <ol className="rm-products">
        {action.products.map(product => <li key={product.id}>
          <strong>{product.name}</strong><p>{product.reason}</p>
          <p className="rm-meta">{product.check}</p><SourceLink url={product.url} label="Условия продукта ПСБ" />
        </li>)}
      </ol> : action?.kind === 'risk' && <p className="rm-case-timing">{action.rule.product}.</p>}
      <div className="rm-inline">
        {!completed && <button type="button" className={active ? 'rm-secondary' : 'rm-primary'}
          onClick={() => onWorkChange(active ? null : { status: 'active' })}>
          {active ? 'Вернуть в новые' : 'Взять в работу'}
        </button>}
        {!completed && <CompletionForm event={event} title={title} onComplete={onWorkChange} />}
        <ShareDialog event={event} action={action} />
      </div>
    </section>
    <CompanyHistory event={event} refresh={() => setAttempt(value => value + 1)} />
    <Sources event={event} action={action} />
  </section>
}
