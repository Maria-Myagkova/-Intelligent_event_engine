import { useEffect, useState } from 'react'
import { api, sourceUrl } from './api'
import { formatDay } from './radarData'
import { SyntheticDataset } from './SyntheticDataset'

type Company = { inn: string; name: string; covered_triggers: string[] }
type Coverage = { as_of: string; companies: Company[]; mapped_triggers: string[]; catalog_size: number }
type Demo = { id: number; title: string }
type Trigger = { trigger_id: string; name: string; status: string; score_1_100: number }
type Priority = { score_1_100: number | null }
type Result = {
  title?: string
  priority: { opportunity: Priority; risk: Priority }
  triggers: Trigger[]
  evidence?: { event_id: string; trigger_id: string; title: string; source_url: string }[]
  reason: string
}

const triggerStatus: Record<string, string> = {
  confirmed_fact: 'Подтверждённое наблюдение',
  unverified_candidate: 'Требует проверки',
  forecast: 'Прогноз',
}

export function Scoring({ requestedInn = '', requestedCompanyId = '' }: { requestedInn?: string; requestedCompanyId?: string }) {
  const [coverage, setCoverage] = useState<Coverage>()
  const [demos, setDemos] = useState<Demo[]>([])
  const [mode, setMode] = useState<'real' | 'demo' | 'dataset'>(requestedInn ? 'real' : 'dataset')
  const [inn, setInn] = useState(requestedInn)
  const [demo, setDemo] = useState('0')
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  const [setupError, setSetupError] = useState('')
  const [demoError, setDemoError] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    void api<Coverage>('/api/v1/radar/priority/coverage', { signal }).then(data => {
      if (signal.aborted) return
      setCoverage(data)
      setInn(current => current || (data.companies.find(company => company.covered_triggers.length)
        ?? data.companies[0])?.inn || '')
    }).catch(error => { if (!signal.aborted) setSetupError(error.message) })
    void api<Demo[]>('/api/v1/radar/priority/demos', { signal }).then(data => {
      if (!signal.aborted) setDemos(data)
    }).catch(error => { if (!signal.aborted) setDemoError(error.message) })
    return () => controller.abort()
  }, [])

  const path = mode === 'real'
    ? inn && `/api/v1/radar/companies/${encodeURIComponent(inn)}/priority`
    : mode === 'demo' && demos.length > 0 && `/api/v1/radar/priority/demos/${demo}`
  useEffect(() => {
    setResult(undefined)
    setError('')
    if (!path) {
      setLoading(false)
      return
    }
    const controller = new AbortController()
    const { signal } = controller
    setLoading(true)
    void api<Result>(path, { signal }).then(data => {
      if (!signal.aborted) setResult(data)
    }).catch(error => { if (!signal.aborted) setError(error.message) })
      .finally(() => { if (!signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [path])

  const present = result?.triggers.filter(trigger => trigger.status !== 'missing_source') ?? []
  const coveredCompanies = coverage?.companies.filter(company => company.covered_triggers.length).length

  return <section aria-labelledby="scoring-title">
    <header className="rm-title">
      <h1 id="scoring-title">Скоринг компаний</h1>
      <p>Балл от 1 до 100 показывает экспериментальный приоритет проверки.</p>
    </header>
    <div className="rm-panel rm-case-action">
      <div className="rm-inline" aria-label="Данные для скоринга">
        <button type="button" className={mode === 'dataset' ? 'rm-primary' : 'rm-secondary'}
          aria-pressed={mode === 'dataset'} onClick={() => setMode('dataset')}>Синтетический датасет</button>
        <button type="button" className={mode === 'real' ? 'rm-primary' : 'rm-secondary'}
          aria-pressed={mode === 'real'} onClick={() => setMode('real')}>Данные пилота</button>
        <button type="button" className={mode === 'demo' ? 'rm-primary' : 'rm-secondary'}
          aria-pressed={mode === 'demo'} onClick={() => setMode('demo')}>Синтетическое демо</button>
      </div>
      {mode === 'dataset' ? <SyntheticDataset requestedCompanyId={requestedCompanyId} /> : mode === 'real' ? <>
        {coverage && <p className="rm-meta">На {formatDay(coverage.as_of)} сопоставлены
          {' '}{coverage.mapped_triggers.length} из {coverage.catalog_size} типов триггеров.
          {' '}Есть подходящие наблюдения по {coveredCompanies} из {coverage.companies.length} компаний.</p>}
        {setupError && <p role="alert">{setupError}</p>}
        <label>Компания <select value={inn} onChange={event => setInn(event.target.value)} disabled={!coverage}>
          {inn && !coverage?.companies.some(company => company.inn === inn)
            && <option value={inn}>{inn}</option>}
          {coverage?.companies.map(company => <option value={company.inn} key={company.inn}>
            {company.name} · {company.inn}
          </option>)}
        </select></label>
      </> : <>
        <p className="rm-meta">Вымышленные компании, документы и события из модельного архива.</p>
        {demoError && <p role="alert">{demoError}</p>}
        <label>Сценарий <select value={demo} onChange={event => setDemo(event.target.value)} disabled={!demos.length}>
          {demos.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}
        </select></label>
      </>}
      {loading && <p role="status">Рассчитываем приоритет…</p>}
      {error && <p role="alert">{error}</p>}
      {result && <>
        <dl className="rm-rule-details">
          <div><dt>Проверить потребность в финансировании</dt><dd>
            {result.priority.opportunity.score_1_100 ?? 'Недостаточно данных'}
          </dd></div>
          <div><dt>Проверить риск</dt><dd>{result.priority.risk.score_1_100 ?? 'Недостаточно данных'}</dd></div>
        </dl>
        {mode === 'demo' && <p>{result.reason}</p>}
        {present.length > 0 && <details open>
          <summary>Триггеры с данными</summary>
          <dl className="rm-rule-details">{present.map(trigger => <div key={trigger.trigger_id}>
            <dt>{trigger.trigger_id} · {trigger.name}</dt>
            <dd>{trigger.status === 'rule_not_matched' ? 'Условие правила не выполнено'
              : `${trigger.score_1_100} · ${triggerStatus[trigger.status] ?? trigger.status}`}</dd>
          </div>)}</dl>
        </details>}
        {Boolean(result.evidence?.length) && <details>
          <summary>Источники наблюдений</summary>
          <ul>{result.evidence?.map(item => {
            const url = sourceUrl(item.source_url)
            return <li key={`${item.event_id}:${item.trigger_id}`}>{item.trigger_id} · {url
              ? <a href={url} target="_blank" rel="noreferrer">{item.title}</a>
              : item.title}</li>
          })}</ul>
        </details>}
      </>}
    </div>
  </section>
}
