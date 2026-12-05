import { useEffect, useState } from 'react'

type Lane = 'ready' | 'review' | 'market'
type Proof = { quote: string; url?: string; locator?: { xml_file: string; record_id: string } }
type Card = {
  id: string; lane: Lane; event_type: string; subject: string; inn: string | null; description: string
  modality: string; period: string | null
  source: { name: string; url: string; published_at: string | null }
  display_facts: { label: string; value: string }[]; review_reasons: string[]
  identity: {
    company?: { name: string; okved_main: string; category: string } | null
    evidence: Proof[]; candidates?: { inn: string; name: string; region: string }[]
  }
  evidence?: Proof[]
  context?: { title: string; date: string | null; value?: string; currency?: string; url: string }[]
}
const lanes: Record<Lane, string> = { ready: 'События с ИНН', review: 'На уточнении', market: 'Рынок и программы' }
const names: Record<string, string> = {
  tax_debt: 'Налоговая задолженность', business_expansion: 'Расширение', funding_raised: 'Финансирование',
  support_program: 'Программа поддержки', industry_change: 'Изменение рынка', contract_signed: 'Договор',
  business_closure: 'Закрытие объектов', other_business_event: 'Другой факт бизнеса', grant_awarded: 'Грант',
  sales_channel: 'Канал сбыта', foreign_trade: 'ВЭД',
}
const categories: Record<string, string> = { micro: 'Микропредприятие', small: 'Малое предприятие', medium: 'Среднее предприятие' }
const day = (value: string | null) => value
  ? new Date(value).toLocaleDateString('ru-RU', { timeZone: 'Europe/Moscow' }) : 'Не сообщена'
async function get<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal })
  if (!response.ok) throw new Error('API ' + response.status)
  return response.json()
}

export function Radar() {
  const [lane, setLane] = useState<Lane>('ready')
  const [page, setPage] = useState(0)
  const [items, setItems] = useState<Card[]>([])
  const [counts, setCounts] = useState({ ready: 0, review: 0, market: 0 })
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<Card | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    async function update() {
      try {
        const result = await get<{ items: Card[]; counts: typeof counts }>(
          '/api/v1/radar/events?lane=' + lane + '&limit=20&offset=' + page * 20, controller.signal)
        if (!controller.signal.aborted) { setItems(result.items); setCounts(result.counts); setError(''); setLoading(false) }
      } catch (err) {
        if (!controller.signal.aborted) { setError(String(err)); setLoading(false) }
      }
    }
    void update()
    const timer = setInterval(() => void update(), 6000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [lane, page])
  useEffect(() => {
    const controller = new AbortController()
    setDetail(null)
    if (selected) void get<Card>('/api/v1/radar/events/' + encodeURIComponent(selected), controller.signal)
      .then(value => { if (!controller.signal.aborted) setDetail(value) })
      .catch(err => { if (!controller.signal.aborted) setError(String(err)) })
    return () => controller.abort()
  }, [selected])
  return <section className="panel">
    <div className="panel-toolbar" style={{ flexWrap: 'wrap', gap: 12 }}>
      {(Object.keys(lanes) as Lane[]).map(key => <button key={key} className={lane === key ? 'primary' : 'secondary'}
        onClick={() => { setLane(key); setPage(0); setSelected(null) }}>{lanes[key]} · {counts[key]}</button>)}
    </div>
    <p className="muted" style={{ padding: '0 24px' }}>{lane === 'ready'
      ? 'Компания установлена. Факты доступны для проверки продуктовых правил.'
      : lane === 'review' ? 'Сохраняем событие и показываем, какие сведения ещё нужны.'
      : 'Отраслевые изменения и условия программ. Компании-получатели определяются отдельно.'}</p>
    {error && <p role="alert" className="error-text" style={{ padding: 24 }}>{error}</p>}
    {loading ? <p className="empty">Загружаем события…</p> : items.length === 0
      ? <p className="empty">В этой группе пока нет событий</p>
      : items.map(item => <div key={item.id} className="document-row"><div className="doc-title">
        <small>{names[item.event_type] ?? item.event_type} · {item.modality === 'plan' ? 'План' : item.modality === 'hypothesis' ? 'Предположение' : 'Факт источника'}</small>
        <h3>{item.subject}</h3>{item.inn && <b>ИНН {item.inn}</b>}<p>{item.description}</p>
        <small>{item.source.name} · Публикация {day(item.source.published_at)}{item.period && ' · Период события ' + item.period}</small>
        {item.review_reasons.map(reason => <small key={reason}>{reason}</small>)}</div>
        <button className="secondary" onClick={() => setSelected(item.id)}>Факты и источники</button></div>)}
    <div className="panel-toolbar"><button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Назад</button>
      <span>{page + 1}</span><button className="secondary" disabled={(page + 1) * 20 >= counts[lane]} onClick={() => setPage(page + 1)}>Далее</button></div>
    {selected && <div className="overlay drawer-overlay" onClick={() => setSelected(null)}>
      <section className="drawer" role="dialog" aria-modal="true" aria-label="Факты события" onClick={event => event.stopPropagation()}>
        <button className="close" aria-label="Закрыть" onClick={() => setSelected(null)}>×</button>
        {!detail ? <p>Загружаем доказательства…</p> : <><div className="eyebrow">{lanes[detail.lane]}</div>
          <h2>{detail.subject}</h2>{detail.inn && <h3>ИНН {detail.inn}</h3>}<p>{detail.description}</p>
          {detail.review_reasons.length > 0 && <div className="notice">{detail.review_reasons.map(reason => <p key={reason}>{reason}</p>)}</div>}
          <h3>Подтверждённые сведения</h3><dl className="facts">{detail.display_facts.map((fact, i) => <div key={i}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}</dl>
          <a href={detail.source.url} target="_blank" rel="noreferrer">Открыть публикацию · {detail.source.name}</a>
          {detail.identity.company && <div className="notice"><b>{detail.identity.company.name}</b><p>ОКВЭД {detail.identity.company.okved_main} · {categories[detail.identity.company.category] ?? detail.identity.company.category}</p></div>}
          {detail.identity.candidates?.map(candidate => <div className="notice" key={candidate.inn}>Кандидат · {candidate.name}<p>ИНН {candidate.inn} · {candidate.region}</p></div>)}
          {detail.identity.evidence.map((proof, i) => <div className="evidence" key={'identity-' + i}><blockquote>{proof.quote}</blockquote>
            {proof.url && <a href={proof.url} target="_blank" rel="noreferrer">Источник реквизитов</a>}</div>)}
          <h3>Доказательства события</h3>{detail.evidence?.map((proof, i) => <div className="evidence" key={i}><blockquote>{proof.quote}</blockquote>
            {proof.locator && <small>{proof.locator.xml_file} · запись {proof.locator.record_id}</small>}
            {proof.url && <a href={proof.url} target="_blank" rel="noreferrer">Исходный выпуск</a>}</div>)}
          {detail.context && detail.context.length > 0 && <><h3>Другие сведения по этому ИНН</h3>
            {detail.context.map((item, i) => <p key={i}><a href={item.url} target="_blank" rel="noreferrer">{item.title}</a>
              {' · ' + (item.date ?? 'Дата неизвестна') + ' ' + (item.value ?? '') + ' ' + (item.currency ?? '')}</p>)}</>}
          <details><summary>JSON для интеграции</summary><pre>{JSON.stringify(detail, null, 2)}</pre></details>
        </>}
      </section></div>}
  </section>
}
