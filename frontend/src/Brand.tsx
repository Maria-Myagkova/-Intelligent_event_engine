export function Brand() {
  return <span className="rm-brand">
    <svg className="rm-psb-symbol" viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <path d="M3 3h15v15H3z" fill="var(--orange)" />
      <path d="M18 18h15v15H18z" fill="var(--violet)" />
      <path d="m18 3 15 15H18zM3 18l15 15H3z" fill="var(--violet)" />
    </svg>
    <span className="rm-psb-wordmark">ПСБ</span><span className="rm-brand-divider" /><span className="rm-brand-product">Радар</span>
  </span>
}

export function NavIcon({ name }: { name: string }) {
  return <svg className="rm-nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {name === 'events' && <><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h5" /></>}
    {name === 'dashboard' && <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><path d="M14 21v-4m3.5 4v-7m3.5 7v-10" /></>}
    {name === 'products' && <><rect x="3" y="7" width="18" height="14" rx="2" /><path d="M8 7V3h8v4M3 12h18m-11 0v3h4v-3" /></>}
    {name === 'history' && <><path d="M3 10a9 9 0 1 1 2 8M3 4v6h6" /><path d="M12 7v5l3 2" /></>}
    {name === 'catalog' && <><path d="M4 3h6v18H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm6 0h6v18h-6m6-17 4-1 3 17-5 1M6 7h1m6 0h1" /></>}
  </svg>
}
