import { sampleMode } from './sampleData'

export type CompletedWork = {
  status: 'completed'
  subject: string
  title: string
  comment: string
  completedAt: string
}

export type EventWork = { status: 'active' } | CompletedWork

const legacyKey = sampleMode ? 'psb-radar.work.sample.v1' : 'psb-radar.work.v1'
export const workKey = legacyKey.replace(/\.v1$/, '.v2')

export function readWork(): Map<string, EventWork> | null {
  try {
    const saved = localStorage.getItem(workKey)
    if (saved === null) {
      const legacy: unknown = JSON.parse(localStorage.getItem(legacyKey) ?? '[]')
      return new Map(
        (Array.isArray(legacy) ? legacy : [])
          .filter((id): id is string => typeof id === 'string')
          .map(id => [id, { status: 'active' }]),
      )
    }

    const entries: unknown = JSON.parse(saved)
    if (!Array.isArray(entries)) return null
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
  } catch {
    return null
  }
}
