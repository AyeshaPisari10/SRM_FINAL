import type { AlertRecord } from '../types/api'

/** One-line description for cards: new alerts (summary/body) and legacy AUTO rows (variables only). */
export function alertDescriptionSnippet(a: AlertRecord): string | null {
  const raw = a.risk_context_json
  if (raw && raw.trim()) {
    try {
      const o = JSON.parse(raw) as Record<string, unknown>
      for (const k of ['summary', 'headline', 'reason', 'message', 'trend_detail']) {
        const v = o[k]
        if (typeof v === 'string' && v.trim()) return v.trim()
      }
      const drv = o.primary_risk_driver
      const rid = o.rule_id
      if (typeof drv === 'string' && drv.trim()) {
        const tail = typeof rid === 'string' && rid.trim() ? ` · rule ${rid}` : ''
        return `Primary risk: ${drv.trim()}${tail}`
      }
      const vars = o.variables
      if (vars && typeof vars === 'object' && vars !== null) {
        const v = vars as Record<string, unknown>
        const parts: string[] = []
        const order = ['overall', 'performance', 'financial', 'geo', 'dependency'] as const
        for (const key of order) {
          const n = v[key]
          if (typeof n === 'number' && !Number.isNaN(n)) parts.push(`${key} ${n.toFixed(1)}`)
        }
        if (parts.length) return `Scores: ${parts.join(' · ')}`
      }
    } catch {
      /* ignore */
    }
  }
  const firstBody = a.body?.trim().split('\n').find((line) => line.trim())
  if (firstBody) return firstBody.trim()
  return null
}
