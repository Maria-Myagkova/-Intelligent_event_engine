import { useEffect, useState } from 'react'
import { api, sourceUrl } from './api'
import { Badge } from './Radar'
import { formatDay, radarLink } from './radarData'
import type { Recommendation } from './radarData'
import './companyProducts.css'

type DirectoryCompany = {
  company_id: string
  name?: string
  active?: boolean
  has_products?: boolean
}

const basisLabels = {
  offer: 'По фактам события',
  hypothesis: 'Гипотеза для проверки',
  observed: 'Учебное наблюдение',
  forecast: 'Учебный прогноз',
}
type Product = Recommendation & {
  basis: keyof typeof basisLabels
  trigger_id: string | null
  evidence_title: string
  evidence_date?: string
  source_url?: string
}
type Portfolio = {
  company_id: string
  name: string
  as_of: string
  status: 'ranked' | 'inactive' | 'insufficient_data'
  products: Product[]
  risk_checks: { trigger_id: string; title: string; check: string; source_url?: string }[]
  forecasts: { trigger_id: string; title: string; route: 'risk' | 'opportunity'; horizon_days: number; model_score: number }[]
  observations: { trigger_id: string; title: string; status: string; event_id: string; date: string; url?: string }[]
}

const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })

function External({ url, children }: { url?: string; children: string }) {
  const href = sourceUrl(url)
  return href && <a href={href} target="_blank" rel="noopener noreferrer">{children} ↗</a>
}

function PortfolioDetails({ portfolio, demo }: { portfolio: Portfolio; demo: boolean }) {
  const { products, risk_checks: risks, forecasts, observations } = portfolio
  return <section className="rp-details" aria-label="Результаты по компании">
    <header className="rp-company">
      <p className="rm-meta">{demo ? 'Учебный срез' : `ИНН ${portfolio.company_id}`} · {formatDay(portfolio.as_of)}</p>
      <h2>{portfolio.name}</h2>
    </header>
    <section className="rm-panel rp-section" aria-labelledby="rp-product-title">
      <h3 id="rp-product-title">Продукты к обсуждению</h3>
      {!products.length && <p>{portfolio.status === 'inactive'
        ? 'В справочнике нет действующей записи МСП по компании.'
        : 'Пока нет сигнала, по которому можно подобрать продукт.'}</p>}
      {products.map(product => <article className="rp-product" key={product.id}>
        <Badge>{basisLabels[product.basis]}</Badge>
        <h4>{product.name}</h4>
        <p className="rm-meta">{[product.trigger_id, product.evidence_title,
          product.evidence_date && formatDay(product.evidence_date)].filter(Boolean).join(' · ')}</p>
        <p>{product.reason}</p>
        {product.condition && <p className="rp-product-line"><strong>Когда подходит</strong><span>{product.condition}</span></p>}
        <p className="rp-product-line"><strong>Проверить</strong><span>{product.check}</span></p>
        <div className="rm-inline"><External url={product.url}>Условия ПСБ</External>
          <External url={product.source_url}>Источник события</External></div>
      </article>)}
    </section>
    {!!risks.length && <section className="rm-panel rp-section rp-risk" aria-labelledby="rp-risk-title">
      <h3 id="rp-risk-title">Что сверить по рискам</h3>
      {risks.map(risk => <div key={risk.trigger_id} className="rp-record">
        <strong>{risk.trigger_id} · {risk.title}</strong>
        <p>{risk.check}</p><External url={risk.source_url}>Источник риска</External>
      </div>)}
    </section>}
    <section className="rm-panel rp-section" aria-labelledby="rp-forecast-title">
      <h3 id="rp-forecast-title">{demo ? 'Прогноз триггеров' : 'Наблюдаемые триггеры'}</h3>
      {demo ? <>
        <p className="rm-meta">Существующая модель LightGBM выделяет сигналы выше порога на синтетической выборке. Оценка относится к событию и не является вероятностью покупки продукта реальным клиентом.</p>
        {!forecasts.length && <p>На этом срезе ни один доступный сигнал не превысил порог.</p>}
        {forecasts.map(item => <div key={item.trigger_id} className="rp-record rp-forecast">
          <div><strong>{item.trigger_id} · {item.title}</strong>
            <p className="rm-meta">{item.horizon_days} дней · {item.route === 'risk' ? 'Риск' : 'Коммерческий сигнал'}</p></div>
          <span aria-label="Оценка модели">{percent.format(item.model_score)}</span>
        </div>)}
      </> : <>
        <p className="rm-meta">Для прогноза по открытым данным пилота нужна история исходов.</p>
        {!observations.length && <p>За последние 120 дней нет подтверждённых событий или планов с известным триггером.</p>}
        {observations.map(item => <div key={item.event_id} className="rp-record">
          <a href={radarLink('events', item.event_id)}>{item.trigger_id} · {item.title}</a>
          <p className="rm-meta">{formatDay(item.date)} · {item.status === 'plan' ? 'План' : 'Факт'}</p>
        </div>)}
      </>}
    </section>
  </section>
}

export function CompanyProducts({ companyId }: { companyId?: string }) {
  const [mode, setMode] = useState<'pilot' | 'demo'>(() => companyId?.startsWith('SYN-PSB-') ? 'demo' : 'pilot')
  const [queries, setQueries] = useState({ pilot: '', demo: '' })
  const [directory, setDirectory] = useState<DirectoryCompany[]>([])
  const [directoryError, setDirectoryError] = useState('')
  const [pending, setPending] = useState(true)
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null)
  const [portfolioError, setPortfolioError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [offset, setOffset] = useState(0)
  const [total, setTotal] = useState(0)
  const demo = mode === 'demo'
  const query = queries[mode]
  const filter = query.trim()
  const demoQuery = demo ? filter : ''
  const routeDemo = companyId?.startsWith('SYN-PSB-')
  const results = demo ? directory : directory.filter(item =>
    `${item.name} ${item.company_id}`.toLocaleLowerCase('ru').includes(filter.toLocaleLowerCase('ru')))
  const selected = companyId && routeDemo === demo ? companyId : results[0]?.company_id

  useEffect(() => {
    if (companyId) {
      setMode(routeDemo ? 'demo' : 'pilot')
    }
  }, [companyId, routeDemo])

  useEffect(() => {
    const request = new AbortController()
    setDirectory([])
    setDirectoryError('')
    setPending(true)
    const params = new URLSearchParams({ limit: '25', offset: String(offset), cohort: 'test' })
    if (demoQuery) params.set('query', demoQuery)
    const url = demo ? `/api/v1/radar/priority/synthetic?${params}` : '/api/v1/radar/companies'
    void api<{ items: DirectoryCompany[]; total?: number }>(url, { signal: request.signal }).then(data => {
      if (!request.signal.aborted) {
        setDirectory(data.items)
        setTotal(data.total ?? data.items.length)
      }
    }).catch(error => {
      if (!request.signal.aborted) setDirectoryError(error.message)
    }).finally(() => {
      if (!request.signal.aborted) setPending(false)
    })
    return () => request.abort()
  }, [demo, demoQuery, offset, attempt])

  useEffect(() => {
    setPortfolio(null)
    setPortfolioError('')
    if (!selected) return
    const request = new AbortController()
    const group = selected.startsWith('SYN-PSB-') ? 'priority/synthetic' : 'companies'
    void api<Portfolio>(`/api/v1/radar/${group}/${encodeURIComponent(selected)}/products`, { signal: request.signal })
      .then(data => { if (!request.signal.aborted) setPortfolio(data) })
      .catch(error => { if (!request.signal.aborted) setPortfolioError(error.message) })
    return () => request.abort()
  }, [selected, attempt])

  function chooseMode(next: 'pilot' | 'demo') {
    if (mode === next) return
    setQueries(current => ({ ...current, [next]: '' }))
    setDirectory([])
    setOffset(0)
    setMode(next)
    if (companyId) window.location.hash = radarLink('products')
  }

  return <section aria-labelledby="rp-title">
    <header className="rm-title">
      <div><h1 id="rp-title">Продукты ПСБ</h1><p>Подбор продуктов и триггеры по компании</p></div>
    </header>
    <div className="rp-modes rm-inline" role="group" aria-label="Источник данных">
      <button type="button" className={demo ? 'rm-secondary' : 'rm-primary'} aria-pressed={!demo}
        onClick={() => chooseMode('pilot')}>Компании пилота</button>
      <button type="button" className={demo ? 'rm-primary' : 'rm-secondary'} aria-pressed={demo}
        onClick={() => chooseMode('demo')}>Учебные прогнозы</button>
    </div>
    {demo && <p className="rp-demo-note">Учебный режим: компании и события синтетические. Продукты взяты из каталога ПСБ со ссылками на сайт банка. Рекомендации рассчитываются при выборе компании и не добавляются в рабочую ленту.</p>}
    <div className="rp-layout">
      <aside className="rm-panel rp-directory" aria-label="Справочник компаний">
        <label className="rm-filter-field">
          <span>{demo ? 'Код учебной компании' : 'Компания или ИНН'}</span>
          <input type="search" value={query} onChange={event => {
            const value = event.target.value
            setQueries(current => ({ ...current, [mode]: value }))
            setOffset(0)
            if (companyId) window.location.hash = radarLink('products')
          }} placeholder={demo ? 'SYN-PSB-023045' : 'Введите название или ИНН'} />
        </label>
        {pending && <p role="status">Загружаем компании…</p>}
        {directoryError && <p role="alert">{directoryError} <button type="button" className="rm-text-button"
          onClick={() => setAttempt(attempt + 1)}>Повторить</button></p>}
        {!pending && !directoryError && !results.length && <p>Совпадений нет.</p>}
        <ul>
          {results.map(item => <li key={item.company_id}><a href={radarLink('products', item.company_id)}
            aria-current={selected === item.company_id ? 'true' : undefined}>
            <strong>{item.name || item.company_id}</strong>
            {item.name && <span className="rm-meta">{item.company_id}{item.has_products ? ' · Есть продукт' : ''}</span>}
          </a></li>)}
        </ul>
        {demo && !pending && !directoryError && total > 0 && <nav className="rp-pagination" aria-label="Страницы учебных компаний">
          <p className="rm-meta">{offset + 1}–{Math.min(offset + results.length, total)} из {total.toLocaleString('ru-RU')} компаний</p>
          <div className="rm-inline">
            <button type="button" className="rm-secondary" disabled={offset === 0} onClick={() => {
              setOffset(current => Math.max(0, current - 25))
              if (companyId) window.location.hash = radarLink('products')
            }}>Назад</button>
            <button type="button" className="rm-secondary" disabled={offset + results.length >= total} onClick={() => {
              setOffset(current => current + 25)
              if (companyId) window.location.hash = radarLink('products')
            }}>Дальше</button>
          </div>
        </nav>}
      </aside>
      {portfolio && portfolio.company_id === selected && <PortfolioDetails portfolio={portfolio} demo={demo} />}
      {selected && portfolio?.company_id !== selected && <div className="rm-panel rp-section">
        {portfolioError ? <p role="alert">{portfolioError} <button type="button" className="rm-text-button"
          onClick={() => setAttempt(attempt + 1)}>Повторить</button></p> : <p role="status">Подбираем продукты…</p>}
      </div>}
    </div>
  </section>
}
