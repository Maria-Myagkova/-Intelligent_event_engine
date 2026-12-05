import { useEffect, useRef, useState } from 'react'
import { sourceUrl } from './api'
import { Badge } from './Radar'
import { actionFor, eventLabels, formatDay, formatStamp, laneLabels, loadEvent, radarLink } from './radarData'
import type { DataMode, EventCard, ManagerAction, Proof } from './radarData'

function SourceLink({ url, label = 'Открыть источник' }: { url?: string | null; label?: string }) {
  const href = sourceUrl(url)
  return href && <a href={href} target="_blank" rel="noopener noreferrer">{label} ↗</a>
}

function ProofItem({ proof }: { proof: Proof }) {
  return <div>
    <blockquote>{proof.quote}</blockquote>
    {proof.locator && <p className="rm-meta">{proof.locator.xml_file} · запись {proof.locator.record_id}</p>}
    <SourceLink url={proof.url} />
  </div>
}

function ShareDialog({ event, action, section, mode }: {
  event: EventCard
  action: ManagerAction | null
  section: 'signals' | 'events'
  mode: DataMode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const summaryField = useRef<HTMLTextAreaElement>(null)
  const linkField = useRef<HTMLInputElement>(null)
  const [message, setMessage] = useState('')
  const link = new URL(radarLink(section, event.id, mode), window.location.href).href
  const note = [
    mode === 'synthetic' && event.synthetic_company_id && `Синтетика · ${event.synthetic_company_id}`,
    `${event.subject}${event.inn ? ' · ИНН ' + event.inn : ''}`,
    eventLabels[event.event_type] ?? 'Событие компании',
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
  const extraProofs = event.evidence?.filter(proof => proof.quote.trim() !== event.description.trim()) ?? []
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
    {event.description && <p className="rm-record-text">{event.description}</p>}
    <SourceLink url={event.source.url} label={event.source.name === 'ЕИС' ? 'Открыть запись в ЕИС' : 'Открыть публикацию'} />
    {action && <div className="rm-proof-rules">
      <h3>Сработавший триггер</h3>
      <ul><li><Badge>{action.rule.id}</Badge><div>{action.rule.name}<p className="rm-meta">{action.why}</p></div></li></ul>
    </div>}
    {event.display_facts.length > 0 && <details>
      <summary>Сведения из источника</summary>
      <dl className="rm-rule-details">{event.display_facts.map(({ label, value }, index) => (
        <div key={index}><dt>{label}</dt><dd>{value}</dd></div>
      ))}</dl>
    </details>}
    {extraProofs.length > 0 && <details>
      <summary>Подтверждающие фрагменты</summary>
      {extraProofs.map((proof, index) => <ProofItem key={index} proof={proof} />)}
    </details>}
    {(action || hasContext) && <details>
      <summary>Дополнительная проверка</summary>
      {action && <p>{action.rule.checks}</p>}
      {company && <div className="rm-company">
        <strong>{company.name}</strong>
        <p className="rm-meta">{[
          company.inn && `ИНН ${company.inn}`, company.category, company.okved_main && `ОКВЭД ${company.okved_main}`,
        ].filter(Boolean).join(' · ')}</p>
        <SourceLink url={company.source?.url} label="Открыть выпуск реестра МСП" />
      </div>}
      {event.identity.candidates?.map(candidate => <p key={candidate.inn} className="rm-meta">{candidate.name} · ИНН {candidate.inn} · {candidate.region}</p>)}
      {event.identity.evidence.map((proof, index) => <ProofItem key={index} proof={proof} />)}
      {event.context?.map((item, index) => <div key={index} className="rm-company">
        <strong>{item.title}</strong>
        <p className="rm-meta">{[item.date && formatDay(item.date), item.value, item.currency].filter(Boolean).join(' · ')}</p>
        <SourceLink url={item.url} />
      </div>)}
    </details>}
  </section>
}

export function EventDetail({ id, section, mode, active, toggle }: {
  id: string
  section: 'signals' | 'events'
  mode: DataMode
  active: boolean
  toggle: () => void
}) {
  const [event, setEvent] = useState<EventCard | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const back = <a className="rm-back" href={radarLink(section, undefined, mode)}>← {section === 'events' ? 'Ко всем событиям' : 'К сигналам'}</a>

  useEffect(() => {
    const request = new AbortController()
    setError('')
    void loadEvent(id, request.signal, mode).then(result => {
      if (!request.signal.aborted) setEvent(result)
    }).catch(error => {
      if (!request.signal.aborted) setError(error instanceof Error ? error.message : 'Не удалось открыть карточку')
    })
    return () => request.abort()
  }, [id, mode, attempt])

  if (!event) return <section className="rm-case">
    {back}
    <div className="rm-panel rm-empty">
      {error ? <div role="alert" className="rm-inline">{error}
        <button type="button" className="rm-secondary" onClick={() => setAttempt(attempt + 1)}>Повторить</button>
      </div> : <p role="status">Загружаем карточку…</p>}
    </div>
  </section>

  const action = actionFor(event)
  const title = event.title || eventLabels[event.event_type] || 'Событие компании'
  const holder = event.inn && event.subject === `ИНН ${event.inn}`
    ? event.subject : [event.subject, event.inn && `ИНН ${event.inn}`].filter(Boolean).join(' · ')

  return <section className="rm-case" aria-labelledby="case-title">
    {back}
    <header className="rm-title rm-case-title">
      <div className="rm-pills">
        {mode === 'synthetic' && event.synthetic_company_id && <Badge tone="warm">Синтетика</Badge>}
        {action ? <>
          <Badge tone={action.kind === 'risk' ? 'risk' : undefined}>{action.kind === 'risk' ? 'Риск' : 'Продукт'}</Badge>
          <Badge tone={action.urgent ? 'warm' : undefined}>{action.urgency}</Badge>
          <Badge>{action.importance} важность</Badge>
        </> : <Badge tone={event.lane === 'review' ? 'warm' : undefined}>{laneLabels[event.lane]}</Badge>}
        {active && <Badge tone="ok">В работе</Badge>}
      </div>
      <h1 id="case-title">{title}</h1>
      <p>{holder}{event.modality === 'plan' ? ' · План' : event.modality === 'hypothesis' ? ' · Предположение' : ''}</p>
    </header>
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
      {action?.products.length ? <ol className="rm-products">
        {action.products.map(product => <li key={product.id}>
          <strong>{product.name}</strong><p>{product.reason}</p>
          <p className="rm-meta">{product.check}</p><SourceLink url={product.url} label="Условия продукта ПСБ" />
        </li>)}
      </ol> : null}
      {event.initial_sample && <p className="rm-meta">Реальные данные стартового среза. Дата публикации указана в источнике.</p>}
      <div className="rm-inline">
        {action && <button type="button" className={active ? 'rm-secondary' : 'rm-primary'} onClick={toggle}>
          {active ? 'Вернуть в новые' : 'Взять в работу'}
        </button>}
        {(event.inn || event.synthetic_company_id) && <a className="rm-secondary"
          href={radarLink('scoring', event.synthetic_company_id ?? event.inn ?? undefined, mode)}>Скоринг компании</a>}
        <ShareDialog event={event} action={action} section={section} mode={mode} />
      </div>
    </section>
    <Sources event={event} action={action} />
  </section>
}
