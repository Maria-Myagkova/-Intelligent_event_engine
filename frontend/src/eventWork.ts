export type CompletedWork = {
  status: 'completed'
  subject: string
  title: string
  comment: string
  completedAt: string
}

export type EventWork = { status: 'active' } | CompletedWork

export const workKey = 'psb-radar.work.v2'

function readEntries(key: string, legacyKey?: string): Map<string, EventWork> {
  const saved = localStorage.getItem(key)
  if (saved === null) {
    if (!legacyKey) return new Map()
    const legacy: unknown = JSON.parse(localStorage.getItem(legacyKey) ?? '[]')
    return new Map(
      (Array.isArray(legacy) ? legacy : [])
        .filter((id): id is string => typeof id === 'string')
        .map(id => [id, { status: 'active' }]),
    )
  }

  const entries: unknown = JSON.parse(saved)
  if (!Array.isArray(entries)) return new Map()
  const work = new Map<string, EventWork>()
  for (const entry of entries) {
    if (!Array.isArray(entry) || typeof entry[0] !== 'string') continue
    const [id, item] = entry
    if (item?.status === 'active') work.set(id, { status: 'active' })
    if (item?.status === 'completed' && typeof item.subject === 'string' && typeof item.title === 'string'
      && typeof item.comment === 'string' && item.comment.trim()
      && typeof item.completedAt === 'string' && Number.isFinite(Date.parse(item.completedAt))) {
      work.set(id, item)
    }
  }
  return work
}

export function readWork(key = workKey): Map<string, EventWork> | null {
  try {
    if (key !== workKey) return readEntries(key)
    const unified = readEntries(workKey, 'psb-radar.work.v1')
    if (localStorage.getItem(workKey) !== null) return unified
    return new Map([...readEntries('psb-radar.work.sample.v2', 'psb-radar.work.sample.v1'), ...unified])
  } catch {
    return null
  }
}
