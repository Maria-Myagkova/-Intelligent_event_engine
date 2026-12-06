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
  observations: { trigger_id: string; title: string; status: string; event_id: string; date: string; url?: string }[]
}


function External({ url, children }: { url?: string; children: string }) {
  const href = sourceUrl(url)
  return href && <a href={href} target="_blank" rel="noopener noreferrer">{children} ↗</a>
}

function PortfolioDetails({ portfolio }: { portfolio: Portfolio }) {
  const { products, risk_checks: risks, observations } = portfolio
  return <section className="rp-details" aria-label="Результаты по компании">
    <header className="rp-company">
      <p className="rm-meta">ИНН {portfolio.company_id} · {formatDay(portfolio.as_of)}</p>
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
      <h3 id="rp-forecast-title">Наблюдаемые триггеры</h3>
      <p className="rm-meta">Для прогноза по открытым данным пилота нужна история исходов.</p>
      {!observations.length && <p>За последние 120 дней нет подтверждённых событий или планов с известным триггером.</p>}
      {observations.map(item => <div key={item.event_id} className="rp-record">
        <a href={radarLink('events', item.event_id)}>{item.trigger_id} · {item.title}</a>
        <p className="rm-meta">{formatDay(item.date)} · {item.status === 'plan' ? 'План' : 'Факт'}</p>
      </div>)}
    </section>
  </section>
}

export function CompanyProducts({ companyId }: { companyId?: string }) {
  const [query, setQuery] = useState('')
  const [directory, setDirectory] = useState<DirectoryCompany[]>([])
  const [directoryError, setDirectoryError] = useState('')
  const [pending, setPending] = useState(true)
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null)
  const [portfolioError, setPortfolioError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const filter = query.trim().toLocaleLowerCase('ru')
  const results = directory.filter(item =>
    `${item.name} ${item.company_id}`.toLocaleLowerCase('ru').includes(filter))
  const selected = companyId ?? results[0]?.company_id

  useEffect(() => {
    const request = new AbortController()
    setDirectory([])
    setDirectoryError('')
    setPending(true)
    void api<{ items: DirectoryCompany[] }>('/api/v1/radar/companies', { signal: request.signal }).then(data => {
      if (!request.signal.aborted) setDirectory(data.items)
    }).catch(error => {
      if (!request.signal.aborted) setDirectoryError(error.message)
    }).finally(() => {
      if (!request.signal.aborted) setPending(false)
    })
    return () => request.abort()
  }, [attempt])

  useEffect(() => {
    setPortfolio(null)
    setPortfolioError('')
    if (!selected) return
    const request = new AbortController()
    void api<Portfolio>(`/api/v1/radar/companies/${encodeURIComponent(selected)}/products`, { signal: request.signal })
      .then(data => { if (!request.signal.aborted) setPortfolio(data) })
      .catch(error => { if (!request.signal.aborted) setPortfolioError(error.message) })
    return () => request.abort()
  }, [selected, attempt])

  return <section aria-labelledby="rp-title">
    <header className="rm-title">
      <div><h1 id="rp-title">Продукты ПСБ</h1><p>Подбор продуктов и триггеры по компании</p></div>
    </header>
    <div className="rp-layout">
      <aside className="rm-panel rp-directory" aria-label="Справочник компаний">
        <label className="rm-filter-field">
          <span>Компания или ИНН</span>
          <input type="search" value={query} onChange={event => {
            setQuery(event.target.value)
            if (companyId) window.location.hash = radarLink('products')
          }} placeholder="Введите название или ИНН" />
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
      </aside>
      {portfolio && portfolio.company_id === selected && <PortfolioDetails portfolio={portfolio} />}
      {selected && portfolio?.company_id !== selected && <div className="rm-panel rp-section">
        {portfolioError ? <p role="alert">{portfolioError} <button type="button" className="rm-text-button"
          onClick={() => setAttempt(attempt + 1)}>Повторить</button></p> : <p role="status">Подбираем продукты…</p>}
      </div>}
    </div>
  </section>
}
