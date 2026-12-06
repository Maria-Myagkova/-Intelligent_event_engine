import { useRef, useState } from 'react'
import { Badge } from './Radar'
import { sourceUrl } from './api'
import { actionFor, activityDate, eventName, formatDay, radarLink } from './radarData'
import type { EventCard } from './radarData'
import { isMetric } from './eventFacts'
import { triggerCatalog } from './triggerCatalog'
import { contractStages, eventEvidenceStatus, eventTriggerId, graphExamples, stageEvidence } from './triggerGraphData'

const rules = new Map(triggerCatalog.map(rule => [rule.id, rule]))
const procurementIds = new Set<string>(contractStages.map(stage => stage.id))
const number = new Intl.NumberFormat('ru-RU')

function EventEvidence({ event }: { event: EventCard }) {
  const status = eventEvidenceStatus(event)
  const facts = event.display_facts.filter(fact => !['Метод извлечения', 'Отрасль', 'Роль компании'].includes(fact.label))
    .map(fact => ({ ...fact, metric: isMetric(fact) })).sort((a, b) => Number(b.metric) - Number(a.metric))
  const url = sourceUrl(event.source.url)
  return <article className="rm-graph-evidence">
    <header><div><span className="rm-meta">{event.subject !== eventName(event) ? event.subject : 'Публикация источника'}{event.inn && ` · ИНН ${event.inn}`}</span>
      <h3>{eventName(event)}</h3></div><Badge tone={status.tone}>{status.label}</Badge></header>
    <p className="rm-meta">{event.source.name} · <time dateTime={activityDate(event)}>{formatDay(activityDate(event))}</time>
      {event.period && event.period.slice(0, 10) !== activityDate(event).slice(0, 10) && ` · Данные на ${formatDay(event.period)}`}</p>
    {event.description && <p className="rm-graph-description">{event.description}</p>}
    {facts.length > 0 && <dl className="rm-graph-facts">{facts.map((fact, index) => <div key={`${fact.label}:${index}`} data-metric={fact.metric}
      data-wide={['Предмет', 'Описание', 'Организация'].includes(fact.label)}>
      <dt>{fact.label}</dt><dd>{typeof fact.value === 'number' ? number.format(fact.value)
        : /(?:дата|срез|период)/i.test(fact.label) && /^\d{4}-\d{2}-\d{2}(?:T.*)?$/.test(fact.value) ? formatDay(fact.value) : fact.value}</dd>
    </div>)}</dl>}
    {!!event.review_reasons.length && <div className="rm-graph-checks"><h4>Что учитывать</h4><ul>{event.review_reasons.map(reason => <li key={reason}>{reason}</li>)}</ul></div>}
    <div className="rm-inline rm-graph-actions"><a className="rm-primary" href={radarLink('events', event.id)}>Полная карточка события</a>
      {url && <a className="rm-secondary" href={url} target="_blank" rel="noopener noreferrer">Первоисточник ↗</a>}</div>
  </article>
}

export function TriggerGraph({ events, pending, failed }: { events: EventCard[]; pending: boolean; failed: boolean }) {
  const [risk, setRisk] = useState(false)
  const [selectedStage, setSelectedStage] = useState<string | null>(null)
  const [eventId, setEventId] = useState('')
  const [search, setSearch] = useState('')
  const [showRecent, setShowRecent] = useState(false)
  const [limit, setLimit] = useState(6)
  const [contextTab, setContextTab] = useState('event')
  const searchField = useRef<HTMLInputElement>(null)
  const nodeDetails = useRef<HTMLElement>(null)
  const query = search.trim().toLocaleLowerCase('ru')
  const ordered = [...events].sort((a, b) => Date.parse(activityDate(b)) - Date.parse(activityDate(a)))
  const current = ordered.find(event => event.id === eventId)
    ?? ordered.find(event => procurementIds.has(eventTriggerId(event) ?? '')) ?? ordered[0]
  const options = ordered.filter(event => {
    const haystack = `${event.subject} ${eventName(event)} ${event.inn ?? ''} ${eventTriggerId(event) ?? ''}`.toLocaleLowerCase('ru')
    return query.split(/\s+/).every(word => haystack.includes(word))
  })
  const currentId = current && eventTriggerId(current)
  const procurement = Boolean(currentId && procurementIds.has(currentId))
  const selected = selectedStage ?? currentId
  const stage = contractStages.find(node => node.id === selected)
  const selectedRule = selected ? rules.get(selected) : undefined
  const currentRule = currentId ? rules.get(currentId) : undefined
  const rule = procurement ? selectedRule : currentRule
  const group = rule && triggerCatalog.find(item => item.category === rule.category)?.id
  const evidence = current && selected ? stageEvidence(current, ordered, selected) : []
  const examples = graphExamples(ordered)

  function choose(event: EventCard) {
    setEventId(event.id)
    setSelectedStage(null)
    setContextTab('event')
    setRisk(false)
    setSearch('')
    setShowRecent(false)
    searchField.current?.focus({ preventScroll: true })
  }

  function nodeStatus(id: string) {
    const matches = current ? stageEvidence(current, ordered, id) : []
    if (matches.length) return eventEvidenceStatus(matches[0])
    if (risk && id === 'T058') return { label: 'Сценарий', tone: 'warm' as const }
    return { label: 'Нет данных', tone: 'neutral' as const }
  }

  function openStage(id: string) {
    setSelectedStage(id)
    window.requestAnimationFrame(() => nodeDetails.current?.scrollIntoView({ block: 'nearest' }))
  }

  function node(stage: typeof contractStages[number], index: number) {
    const status = nodeStatus(stage.id)
    const isRisk = index > 3
    return <button key={stage.id} type="button" className={`rm-graph-node${isRisk ? ' rm-graph-risk' : ''}`}
      data-muted={risk && index > 1 && !isRisk} aria-pressed={selected === stage.id}
      aria-controls="graph-node-details" onClick={() => openStage(stage.id)}>
      <span className="rm-graph-node-head"><span className="rm-graph-code">{stage.id}</span><Badge tone={status.tone}>{status.label}</Badge></span>
      <strong>{stage.title}</strong><span className="rm-meta">{isRisk ? 'Проверка риска' : 'Исполнение'}</span>
    </button>
  }

  return <section className="rm-panel rm-dashboard-panel" aria-labelledby="graph-title">
    <header className="rm-dashboard-section-head"><div><h2 id="graph-title">Граф триггеров</h2>
      <p className="rm-meta">Факты источников, этапы и действия менеджера</p></div></header>
    {failed && <p className="rm-graph-load-status" role="status">Часть событий не загрузилась. Показаны доступные записи.</p>}
    <div className="rm-graph-controls">
      <label className="rm-filter-field"><span>Найти событие</span><input ref={searchField} type="search" value={search}
        placeholder="Компания, ИНН или триггер" onChange={event => { setSearch(event.target.value); setShowRecent(false); setLimit(6) }} /></label>
      <button className="rm-secondary" type="button" aria-expanded={showRecent && !query} aria-controls="graph-results" disabled={pending}
        onClick={() => { setSearch(''); setShowRecent(!showRecent || Boolean(query)); setLimit(6) }}>{showRecent && !query ? 'Свернуть список' : 'Недавние события'}</button>
      {procurement && <button className="rm-secondary" type="button" aria-pressed={risk} onClick={() => {
        setRisk(!risk); openStage(risk ? currentId! : 'T058')
      }}>Что, если контракт расторгнут?</button>}
    </div>
    <div id="graph-results" hidden={!query && !showRecent} className="rm-graph-results">
      <p className="rm-meta" role="status">{pending ? 'Загружаем события…' : options.length ? `Найдено: ${number.format(options.length)}` : 'По этому запросу событий нет.'}</p>
      <ul>{options.slice(0, limit).map(event => <li key={event.id}><button className="rm-graph-result" type="button"
        aria-pressed={current?.id === event.id} onClick={() => choose(event)}>
        <span className="rm-stack"><strong>{event.subject}</strong>{event.subject !== eventName(event) && <span>{eventName(event)}</span>}</span>
        <span className="rm-stack rm-graph-result-meta"><time className="rm-meta" dateTime={activityDate(event)}>{formatDay(activityDate(event))}</time>
          <Badge tone={eventEvidenceStatus(event).tone}>{eventEvidenceStatus(event).label}</Badge>{eventTriggerId(event) && <Badge>{eventTriggerId(event)}</Badge>}</span>
      </button></li>)}</ul>
      {options.length > limit && <button className="rm-secondary" type="button" onClick={() => setLimit(limit + 6)}>Показать ещё</button>}
    </div>
    {!pending && examples.length > 0 && <div className="rm-graph-examples"><span className="rm-meta">События с данными</span>
      {examples.map(({ label, event }) => <button key={label} className="rm-secondary" type="button" aria-pressed={event.id === current?.id}
        onClick={() => choose(event)}>{label}<span>{event.subject}</span></button>)}</div>}
    {current ? <>
      <div className="rm-graph-current" aria-live="polite"><span className="rm-meta">Выбрано событие</span>
        <strong>{current.subject === eventName(current) ? eventName(current) : `${current.subject} · ${eventName(current)}`}</strong></div>
      {procurement ? <>
        <div className="rm-trigger-graph" data-risk={risk}>
          <div className="rm-graph-flow">{contractStages.slice(0, 4).map((item, index) => node(item, index))}</div>
          <div className="rm-graph-branch" aria-label="Ветка риска после подписания">{contractStages.slice(4).map((item, index) => node(item, index + 4))}</div>
          <p className="rm-meta">Выберите этап, чтобы увидеть запись источника или перечень недостающих данных. Стрелки показывают возможную последовательность, а не прогноз.</p>
        </div>
        <section ref={nodeDetails} className="rm-graph-detail" id="graph-node-details" aria-labelledby="graph-node-title">
          <header className="rm-graph-detail-head"><div><span className="rm-meta">Выбранный этап</span><h3 id="graph-node-title">{selected} · {stage?.title ?? selectedRule?.name ?? 'Этап контракта'}</h3></div>
            {selected && !evidence.length && <Badge tone={nodeStatus(selected).tone}>{nodeStatus(selected).label}</Badge>}</header>
          {evidence.length ? evidence.map(event => <EventEvidence key={event.id} event={event} />) : <div className="rm-graph-missing">
            <h4>{risk && selected === 'T058' ? 'Условный сценарий расторжения' : 'Запись об этом этапе не найдена'}</h4>
            <p>{risk && selected === 'T058' ? 'Это сценарий для проверки последствий. Сведения о фактическом расторжении этого контракта не найдены.'
              : 'В загруженных данных нет события с привязкой к этому контракту. Отсутствие записи не означает, что этап не наступил.'}</p>
            <div><strong>Что проверить</strong><p>{stage?.check ?? selectedRule?.checks}</p></div>
            <a className="rm-secondary" href={radarLink('events', current.id)}>Исходная запись контракта</a>
          </div>}
        </section>
      </> : <>
        <div className="rm-context-switch" role="group" aria-label="Сведения о событии">
          <button className="rm-secondary" type="button" aria-pressed={contextTab === 'event'} aria-controls="graph-context-details" onClick={() => setContextTab('event')}>Событие и факты</button>
          <button className="rm-secondary" type="button" aria-pressed={contextTab === 'trigger'} aria-controls="graph-context-details" onClick={() => setContextTab('trigger')}>Триггер {currentId}</button>
          <button className="rm-secondary" type="button" aria-pressed={contextTab === 'action'} aria-controls="graph-context-details" onClick={() => setContextTab('action')}>Следующий шаг</button>
        </div>
        <div id="graph-context-details" className="rm-graph-context-details">
          {contextTab === 'event' && <EventEvidence event={current} />}
          {contextTab === 'trigger' && <div className="rm-graph-missing"><h3>{currentRule ? `${currentId} · ${currentRule.name}` : currentId ? `Триггер ${currentId}` : 'Триггер пока не назначен'}</h3>
            <p>{currentRule?.condition ?? 'Сохранены текст публикации и источник. Данных для назначения конкретного триггера пока недостаточно.'}</p>
            <div><strong>Что проверить</strong><p>{currentRule?.checks ?? 'Установите компанию, её роль, дату и стадию события по первоисточнику.'}</p></div></div>}
          {contextTab === 'action' && <div className="rm-graph-missing"><h3>{actionFor(current)?.next ?? 'Проверить публикацию и применимость к компании'}</h3>
            <p>{actionFor(current)?.why ?? 'Сверьте компанию, её роль, дату и подтверждающий документ. Готовое продуктовое предложение по этой записи не сформировано.'}</p>
            <a className="rm-primary" href={radarLink('events', current.id)}>Открыть карточку события</a></div>}
        </div>
      </>}
      <p className="rm-meta rm-graph-forecast-note">Статусы показывают состояние данных. Вероятность следующего этапа по этому событию не рассчитана.</p>
      {group && <a className="rm-graph-catalog-link" href={radarLink('catalog', group)}>Условия и проверки в каталоге триггеров ↗</a>}
    </> : <p className="rm-meta">{pending ? 'Загружаем события…' : 'Нет доступных событий.'}</p>}
  </section>
}
