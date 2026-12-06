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
