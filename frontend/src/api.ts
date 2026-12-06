const demoStorageKey = 'radar-public-demo'
let publicDemo = false
try {
  publicDemo = sessionStorage.getItem(demoStorageKey) === '1'
} catch {
  // The current page can still open the demo when browser storage is unavailable.
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const headers = new Headers(options?.headers)
  if (publicDemo) headers.set('X-Radar-Demo', '1')
  const response = await fetch(path, { ...options, headers })
  if (!response.ok) {
    if (response.status === 401 && (/^\/api\/v1\/radar\//.test(path) || path.startsWith('/api/v1/access/keys'))) {
      window.dispatchEvent(new Event('radar:session-expired'))
    }
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Ошибка API (${response.status})`)
  }
  const result = await response.json()
  if (path === '/api/v1/access/demo' || path === '/api/v1/access/login' || path === '/api/v1/access/logout') {
    publicDemo = result.role === 'demo'
    try {
      if (publicDemo) sessionStorage.setItem(demoStorageKey, '1')
      else sessionStorage.removeItem(demoStorageKey)
    } catch {
      // Keep using the in-memory state for this page.
    }
  }
  return result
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
