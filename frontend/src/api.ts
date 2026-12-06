export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options)
  if (!response.ok) {
    if (response.status === 401 && (/^\/api\/v1\/radar\//.test(path) || path.startsWith('/api/v1/access/keys'))) {
      window.dispatchEvent(new Event('radar:session-expired'))
    }
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Ошибка API (${response.status})`)
  }
  return response.json()
}

export function sourceUrl(value?: string | null): string | undefined {
  if (!value) return undefined

  try {
    const url = new URL(value)
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href
  } catch {
    return undefined
  }
}

export function sourcePageUrl(value?: string | null): string | undefined {
  const href = sourceUrl(value)
  if (!href) return undefined
  const url = new URL(href)
  if (url.hostname === 'file.nalog.ru' || url.hostname === 'data.nalog.ru') {
    const release = url.pathname.match(/^\/opendata\/(7707329152-[a-z0-9]+)\/data-\d{8}-structure-\d{8}\.zip$/i)
    if (release) return `https://www.nalog.gov.ru/opendata/${release[1]}/`
  }
  if (url.pathname === '/search-proc.json') {
    if (url.hostname === 'rmsp.nalog.ru') return 'https://rmsp.nalog.ru/search.html'
    if (url.hostname === 'rmsp-pp.nalog.ru') return 'https://rmsp-pp.nalog.ru/'
  }
  return href
}
