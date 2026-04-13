import { useMemo } from 'react'
import type { SupplierRow } from '../types/overview'

const PILLARS: {
  id: string
  label: string
  short: string
  scoreKey: keyof SupplierRow
  levelKey: keyof SupplierRow
  accent: string
  border: string
  iconBg: string
}[] = [
  {
    id: 'performance',
    label: 'Operational',
    short: 'O',
    scoreKey: 'performance_risk_score',
    levelKey: 'performance_risk_level',
    accent: 'text-blue-700',
    border: 'border-blue-200',
    iconBg: 'bg-blue-500',
  },
  {
    id: 'financial',
    label: 'Financial',
    short: 'F',
    scoreKey: 'financial_risk_score',
    levelKey: 'financial_risk_level',
    accent: 'text-violet-700',
    border: 'border-violet-200',
    iconBg: 'bg-violet-500',
  },
  {
    id: 'geopolitical',
    label: 'Geopolitical',
    short: 'G',
    scoreKey: 'geopolitical_risk_score',
    levelKey: 'geopolitical_risk_level',
    accent: 'text-amber-700',
    border: 'border-amber-200',
    iconBg: 'bg-amber-500',
  },
  {
    id: 'dependency',
    label: 'Dependency',
    short: 'D',
    scoreKey: 'dependency_risk_score',
    levelKey: 'dependency_risk_level',
    accent: 'text-red-700',
    border: 'border-red-200',
    iconBg: 'bg-red-500',
  },
]

function normalizeLevel(raw: unknown): string {
  if (raw == null || raw === '') return ''
  const s = String(raw).trim().toUpperCase()
  if (['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].includes(s)) return s
  return ''
}

function modeLevel(levels: string[]): string {
  const counts: Record<string, number> = {}
  for (const x of levels) {
    if (!x) continue
    counts[x] = (counts[x] || 0) + 1
  }
  const pairs = Object.entries(counts)
  if (!pairs.length) return '—'
  pairs.sort((a, b) => b[1] - a[1])
  return pairs[0][0]
}

function levelBadgeClass(level: string): string {
  switch (level) {
    case 'LOW':
      return 'bg-emerald-50 text-emerald-800 border-emerald-200'
    case 'MEDIUM':
      return 'bg-amber-50 text-amber-900 border-amber-200'
    case 'HIGH':
      return 'bg-orange-50 text-orange-900 border-orange-200'
    case 'CRITICAL':
      return 'bg-red-50 text-red-800 border-red-200'
    default:
      return 'bg-slate-50 text-slate-600 border-slate-200'
  }
}

export default function OverviewPillarStrip({ rows }: { rows: SupplierRow[] }) {
  const cards = useMemo(() => {
    return PILLARS.map((p) => {
      let sum = 0
      let n = 0
      const lvlList: string[] = []
      let elevated = 0
      for (const r of rows) {
        const sc = r[p.scoreKey]
        if (typeof sc === 'number' && !Number.isNaN(sc)) {
          sum += sc
          n++
        }
        const lv = normalizeLevel(r[p.levelKey])
        if (lv) lvlList.push(lv)
        if (lv === 'HIGH' || lv === 'CRITICAL') elevated++
      }
      const avg = n > 0 ? sum / n : null
      const dominant = modeLevel(lvlList)
      return {
        ...p,
        avg,
        dominant,
        elevated,
      }
    })
  }, [rows])

  return (
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
      {cards.map((c) => (
        <div
          key={c.id}
          className={`relative overflow-hidden rounded-2xl border ${c.border} bg-white p-4 shadow-sm hover:shadow-md transition-shadow`}
        >
          <div className="flex items-start gap-3">
            <div
              className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${c.iconBg} text-sm font-bold text-white shadow-sm`}
              aria-hidden
            >
              {c.short}
            </div>
            <div className="min-w-0 flex-1">
              <p className={`text-[11px] font-semibold uppercase tracking-wider ${c.accent}`}>{c.label}</p>
              <p className="mt-1 text-2xl font-bold tabular-nums text-[#0a1a3a]">
                {c.avg != null ? c.avg.toFixed(1) : '—'}
                <span className="text-xs font-normal text-gray-400 ml-0.5">/100</span>
              </p>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-md border ${levelBadgeClass(c.dominant)}`}>
              {c.dominant} mode
            </span>
            <span className="text-[11px] text-gray-500">
              {c.elevated} high / critical
            </span>
          </div>
        </div>
      ))}
    </div>
  )
}
