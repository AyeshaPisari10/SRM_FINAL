import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import axios from 'axios'
import { avgScore, levelDistribution } from './insightDashboardUtils'
import type { CohortTrendBatchPoint, RiskDist, SupplierRow } from '../../types/overview'

const ACCENT_OVERALL = '#0f172a'

function scoreFmt(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  return n.toFixed(1)
}

function distDelta(a: RiskDist | undefined, b: RiskDist | undefined, key: keyof RiskDist): number | null {
  if (!a || !b) return null
  return (a[key] ?? 0) - (b[key] ?? 0)
}

function trendChip(delta: number | null): string {
  if (delta == null) return ''
  if (delta === 0) return ' →'
  if (delta > 0) return ` ↑${delta}`
  return ` ↓${Math.abs(delta)}`
}

function CountPill({
  label,
  value,
  tone,
  delta,
}: {
  label: string
  value: number
  tone: 'slate' | 'emerald' | 'amber' | 'rose'
  delta: number | null
}) {
  const tones = {
    slate: 'bg-slate-100 text-slate-800 border-slate-200',
    emerald: 'bg-emerald-50 text-emerald-900 border-emerald-200',
    amber: 'bg-amber-50 text-amber-950 border-amber-200',
    rose: 'bg-rose-50 text-rose-900 border-rose-200',
  } as const
  return (
    <div className={`rounded-xl border px-3 py-2 text-center ${tones[tone]}`}>
      <p className="text-[9px] font-bold uppercase tracking-wider opacity-80">{label}</p>
      <p className="mt-0.5 text-xl font-bold tabular-nums">
        {value.toLocaleString()}
        {delta != null && (
          <span className="ml-1 text-xs font-semibold tabular-nums text-slate-600">{trendChip(delta)}</span>
        )}
      </p>
    </div>
  )
}

export default function RiskDimensionSummaryCards({
  rows,
  trendRefreshKey = 0,
}: {
  rows: SupplierRow[]
  focalSupplierId?: string | null
  /** Bump after Refresh data so cohort snapshot trend refetches. */
  trendRefreshKey?: number
}) {
  const avg = avgScore(rows, 'overall_risk_score')
  const dist = useMemo(() => levelDistribution(rows, 'overall_risk_level'), [rows])

  const ids = useMemo(() => rows.map((r) => r.supplier_id).filter(Boolean), [rows])
  const [cohortPoints, setCohortPoints] = useState<CohortTrendBatchPoint[]>([])

  useEffect(() => {
    let cancel = false
    if (ids.length === 0) {
      setCohortPoints([])
      return undefined
    }
    axios
      .post<{ points?: CohortTrendBatchPoint[] }>('/api/store/snapshots/cohort-trend', {
        supplier_ids: ids,
        limit_batches: 8,
      })
      .then((r) => {
        if (!cancel) setCohortPoints(Array.isArray(r.data.points) ? r.data.points : [])
      })
      .catch(() => {
        if (!cancel) setCohortPoints([])
      })
    return () => {
      cancel = true
    }
  }, [ids, trendRefreshKey])

  const newest = cohortPoints[0]
  const prev = cohortPoints[1]
  const dNew = newest?.cohort_rank_distribution
  const dPrev = prev?.cohort_rank_distribution

  const avgDelta =
    newest?.avg_overall != null && prev?.avg_overall != null
      ? round1((newest.avg_overall as number) - (prev.avg_overall as number))
      : null

  return (
    <div
      className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-[0_2px_12px_rgba(15,23,42,0.05)]"
      style={{ borderTopWidth: 3, borderTopColor: ACCENT_OVERALL }}
    >
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:gap-6">
        <div className="flex min-w-0 shrink-0 flex-col justify-center sm:border-r sm:border-slate-100 sm:pr-6">
          <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Overall risk</p>
          <p className="mt-1 text-3xl font-bold tabular-nums text-slate-900">
            {scoreFmt(avg)}
            {avgDelta != null && avgDelta !== 0 && (
              <span className="ml-2 text-lg font-semibold text-slate-600">
                {avgDelta > 0 ? `↑${avgDelta}` : `↓${Math.abs(avgDelta)}`}
              </span>
            )}
            {avgDelta === 0 && cohortPoints.length >= 2 ? (
              <span className="ml-2 text-lg font-semibold text-slate-500">→</span>
            ) : null}
          </p>
          <p className="mt-0.5 text-xs text-slate-500">Average score (0–100)</p>
        </div>
        <div className="grid min-w-0 flex-1 grid-cols-4 gap-2">
          <CountPill label="Low" value={dist.LOW} tone="emerald" delta={distDelta(dNew, dPrev, 'LOW')} />
          <CountPill label="Medium" value={dist.MEDIUM} tone="slate" delta={distDelta(dNew, dPrev, 'MEDIUM')} />
          <CountPill label="High" value={dist.HIGH} tone="amber" delta={distDelta(dNew, dPrev, 'HIGH')} />
          <CountPill label="Critical" value={dist.CRITICAL} tone="rose" delta={distDelta(dNew, dPrev, 'CRITICAL')} />
        </div>
      </div>
      <div className="mt-3 flex justify-end border-t border-slate-100 pt-3">
        <Link
          to="/analysis?pillar=overall"
          className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-[11px] font-semibold text-white shadow-sm hover:bg-slate-800 transition-colors shrink-0"
        >
          View overall risk analysis →
        </Link>
      </div>
    </div>
  )
}

function round1(n: number): number {
  return Math.round(n * 10) / 10
}
