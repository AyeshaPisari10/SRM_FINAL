import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import axios from 'axios'
import {
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { aggregateComponentAverages } from './aggregateComponents'
import {
  avgScore,
  buildCountryAggregates,
  levelDistribution,
  pillarLevelDistributionFinGeo,
} from './insightDashboardUtils'
import {
  narrativeDependency,
  narrativeFinancial,
  narrativeGeo,
  narrativePerformance,
} from './pillarInsights'
import type { SupplierRow } from '../../types/overview'

const RiskMap = lazy(() => import('../RiskMap'))

const ACCENT = {
  geo: '#2563eb',
  op: '#059669',
  dep: '#7c3aed',
  fin: '#d97706',
} as const

function scoreFmt(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  return n.toFixed(1)
}

function modelWeight(m: Record<string, unknown> | undefined): string {
  const w = m && typeof m === 'object' ? (m as { overall_weight?: number }).overall_weight : undefined
  if (w == null || Number.isNaN(Number(w))) return '—'
  return `${Math.round(Number(w) * 100)}%`
}

const PILLAR_BOX =
  'flex min-h-0 flex-col overflow-hidden rounded-2xl border border-slate-200/90 bg-white p-4 shadow-[0_2px_14px_rgba(15,23,42,0.06)]'

/* ── Shared sub-components ────────────────────────────────── */

function KpiBarRow({ label, value, accent }: { label: string; value: number | null | undefined; accent: string }) {
  const pct = value != null ? Math.min(100, Math.max(0, value)) : 0
  return (
    <div className="flex items-center gap-2 text-[11px]">
      <span className="w-[72px] shrink-0 truncate text-slate-600">{label}</span>
      <div className="flex-1 h-[6px] rounded-full bg-slate-100 overflow-hidden">
        <div className="h-full rounded-full transition-all" style={{ width: `${pct}%`, backgroundColor: accent }} />
      </div>
      <span className="w-[32px] text-right font-semibold tabular-nums text-slate-800">{scoreFmt(value)}</span>
    </div>
  )
}

function PillarLink({ to }: { to: string }) {
  return (
    <Link
      to={to}
      className="mt-2 block text-center text-[11px] font-semibold text-blue-600 hover:text-blue-800 hover:underline underline-offset-2"
    >
      View deep-dive analysis →
    </Link>
  )
}

type RiskNarrativeData = {
  executive_summary: string
  key_findings: string[]
  recommendations: string[]
  risk_outlook: string
  source: string
}

function PillarInsight({ children, pillar }: { children: ReactNode; pillar?: string }) {
  const [aiData, setAiData] = useState<RiskNarrativeData | null>(null)
  const [loading, setLoading] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)

  useEffect(() => {
    setAiData(null)
    setExpanded(false)
    setLoadFailed(false)
  }, [pillar])

  useEffect(() => {
    if (!pillar || !expanded) return
    if (aiData?.executive_summary) return
    let cancel = false
    setLoading(true)
    setLoadFailed(false)
    axios
      .post<RiskNarrativeData>('/api/ai/synthesize/risk', { pillar })
      .then((r) => {
        if (!cancel) {
          setAiData(r.data)
          setLoadFailed(!r.data?.executive_summary)
        }
      })
      .catch(() => {
        if (!cancel) {
          setAiData(null)
          setLoadFailed(true)
        }
      })
      .finally(() => {
        if (!cancel) setLoading(false)
      })
    return () => {
      cancel = true
    }
  }, [pillar, expanded, aiData])

  return (
    <div className="mt-3 rounded-lg border border-sky-200/70 bg-gradient-to-br from-sky-50/95 to-white px-3 py-2.5">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="text-[9px] font-bold uppercase tracking-wider text-sky-700">Narrative</p>
        <div className="flex items-center gap-2">
          {loading ? <span className="text-[9px] text-slate-400">Generating…</span> : null}
          {!expanded ? (
            <button
              type="button"
              onClick={() => setExpanded(true)}
              className="rounded-lg border border-sky-300/80 bg-white px-2.5 py-1 text-[9px] font-bold uppercase tracking-wide text-sky-800 shadow-sm hover:bg-sky-50"
            >
              Show full narrative
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setExpanded(false)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[9px] font-semibold text-slate-600 hover:bg-slate-50"
            >
              Hide
            </button>
          )}
        </div>
      </div>

      {!expanded ? (
        <p className="text-[9px] leading-snug text-slate-500">
          Click <span className="font-semibold text-slate-600">Show full narrative</span> for an AI executive summary, findings, and actions. Numbers above stay visible without an extra API call.
        </p>
      ) : loading ? (
        <div className="text-[10px] leading-snug text-slate-500">Loading narrative…</div>
      ) : aiData?.executive_summary ? (
        <div className="space-y-2">
          <p className="text-[11px] leading-relaxed text-slate-800">{aiData.executive_summary}</p>
          {aiData.key_findings.length > 0 && (
            <ul className="list-disc space-y-1 pl-4 text-[10px] leading-snug text-slate-700">
              {aiData.key_findings.map((f, i) => (
                <li key={i}>{f}</li>
              ))}
            </ul>
          )}
          {aiData.recommendations.length > 0 && (
            <div>
              <p className="mb-1 text-[8px] font-bold uppercase tracking-wider text-emerald-700">Suggested actions</p>
              <ol className="list-decimal space-y-1 pl-4 text-[10px] leading-snug text-slate-700">
                {aiData.recommendations.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ol>
            </div>
          )}
          {aiData.risk_outlook ? (
            <p className="text-[10px] italic text-slate-500 border-t border-sky-100/80 pt-2">{aiData.risk_outlook}</p>
          ) : null}
          <p className="text-[8px] text-slate-400">
            {aiData.source === 'llm_synthesizer' ? 'AI-generated from current portfolio stats' : 'Summary (offline fallback)'}
          </p>
        </div>
      ) : loadFailed ? (
        <div className="space-y-2">
          <p className="text-[10px] text-slate-600">AI narrative unavailable. Quick snapshot:</p>
          <div className="text-[10px] leading-snug text-slate-800">{children}</div>
        </div>
      ) : (
        <div className="text-[10px] leading-snug text-slate-500">No narrative returned.</div>
      )}
    </div>
  )
}

function PillarSummaryVisual({
  avgScore: avg,
  dist,
  color,
  label,
  topKpis,
}: {
  avgScore: number | null
  dist: { LOW: number; MEDIUM: number; HIGH: number; CRITICAL: number }
  color: string
  label: string
  topKpis: { label: string; value?: number | null }[]
}) {
  const total = dist.LOW + dist.MEDIUM + dist.HIGH + dist.CRITICAL
  const pctLow = total ? Math.round((dist.LOW / total) * 100) : 0
  const pctMed = total ? Math.round((dist.MEDIUM / total) * 100) : 0
  const pctHigh = total ? Math.round((dist.HIGH / total) * 100) : 0
  const pctCrit = total ? Math.round((dist.CRITICAL / total) * 100) : 0
  const highestKpi = topKpis.reduce<{ label: string; value: number } | null>((best, k) => {
    if (k.value == null) return best
    if (!best || k.value > best.value) return { label: k.label, value: k.value }
    return best
  }, null)

  return (
    <div className="mb-3 rounded-xl border border-slate-200/80 bg-gradient-to-br from-slate-50 to-white p-3">
      <div className="flex items-center gap-3">
        <div className="relative h-16 w-16 shrink-0">
          <svg viewBox="0 0 36 36" className="h-16 w-16 -rotate-90">
            <circle cx="18" cy="18" r="14" fill="none" stroke="#e2e8f0" strokeWidth="3.5" />
            <circle
              cx="18" cy="18" r="14" fill="none"
              stroke={color}
              strokeWidth="3.5"
              strokeDasharray={`${Math.min(100, (avg ?? 0))} ${100 - Math.min(100, (avg ?? 0))}`}
              strokeLinecap="round"
              style={{ transition: 'stroke-dasharray 0.6s ease' }}
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-sm font-bold tabular-nums" style={{ color }}>{scoreFmt(avg)}</span>
            <span className="text-[7px] text-slate-400">/100</span>
          </div>
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[10px] font-bold uppercase tracking-wider text-slate-500">{label} avg</p>
          <div className="mt-1.5 flex h-2 w-full overflow-hidden rounded-full bg-slate-100">
            <div style={{ width: `${pctLow}%` }} className="bg-emerald-400" title={`LOW ${pctLow}%`} />
            <div style={{ width: `${pctMed}%` }} className="bg-slate-400" title={`MEDIUM ${pctMed}%`} />
            <div style={{ width: `${pctHigh}%` }} className="bg-amber-400" title={`HIGH ${pctHigh}%`} />
            <div style={{ width: `${pctCrit}%` }} className="bg-rose-500" title={`CRITICAL ${pctCrit}%`} />
          </div>
          <div className="mt-1 flex justify-between text-[8px] text-slate-500">
            <span>{dist.LOW} Low</span>
            <span>{dist.MEDIUM} Med</span>
            <span>{dist.HIGH} High</span>
            <span className="font-semibold text-rose-600">{dist.CRITICAL} Crit</span>
          </div>
          {highestKpi ? (
            <p className="mt-1.5 text-[10px] text-slate-600">
              Top driver: <span className="font-semibold">{highestKpi.label}</span> ({highestKpi.value.toFixed(1)})
            </p>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function TopSuppliersList({
  rows,
  scoreKey,
  levelKey,
  color,
  title,
}: {
  rows: SupplierRow[]
  scoreKey: keyof SupplierRow
  levelKey: keyof SupplierRow
  color: string
  title: string
}) {
  const sorted = useMemo(() => {
    return [...rows]
      .filter(r => {
        const v = r[scoreKey]
        return v != null && typeof v === 'number' && !Number.isNaN(v)
      })
      .sort((a, b) => {
        const va = Number(a[scoreKey] ?? 0)
        const vb = Number(b[scoreKey] ?? 0)
        return vb - va
      })
      .slice(0, 3)
  }, [rows, scoreKey])

  return (
    <div className="mt-2 rounded-xl border border-slate-100 bg-slate-50/80 p-3">
      <p className="text-[9px] font-bold uppercase tracking-wider text-slate-500 mb-2">{title}</p>
      {sorted.length === 0 ? (
        <p className="text-[11px] text-slate-400">No supplier data.</p>
      ) : (
        <div className="space-y-2">
          {sorted.map((r, i) => {
            const score = Number(r[scoreKey] ?? 0)
            const level = String(r[levelKey] ?? '').toUpperCase()
            const levelCls = level === 'CRITICAL' ? 'bg-rose-100 text-rose-800'
              : level === 'HIGH' ? 'bg-amber-100 text-amber-800'
              : level === 'MEDIUM' ? 'bg-slate-100 text-slate-700'
              : 'bg-emerald-50 text-emerald-800'
            return (
              <div key={r.supplier_id} className="flex items-center gap-2" title={`${r.supplier_name || ''} (${r.supplier_id})`}>
                <span className="text-[10px] font-bold text-slate-400 w-4">{i + 1}</span>
                <div className="min-w-0 flex-1">
                  <p className="text-[11px] font-semibold text-slate-800 leading-tight break-words">{r.supplier_name || r.supplier_id}</p>
                  <p className="text-[10px] font-mono text-slate-400">{r.supplier_id}</p>
                </div>
                <span className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold ${levelCls}`}>{level}</span>
                <span className="shrink-0 text-[11px] font-bold tabular-nums" style={{ color }}>{score.toFixed(1)}</span>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

/* ── FocalSupplierTrendChart (kept but not rendered) ──────── */

type SnapshotMetric = 'overall_score' | 'performance_score' | 'financial_score' | 'geo_score' | 'dependency_score'

const METRIC_OPTIONS: { key: SnapshotMetric; label: string }[] = [
  { key: 'performance_score', label: 'Operational' },
  { key: 'financial_score', label: 'Financial' },
  { key: 'geo_score', label: 'Geopolitical' },
  { key: 'dependency_score', label: 'Dependency' },
  { key: 'overall_score', label: 'Overall' },
]

const METRIC_LABEL: Record<SnapshotMetric, string> = {
  performance_score: 'Operational',
  financial_score: 'Financial',
  geo_score: 'Geopolitical',
  dependency_score: 'Dependency',
  overall_score: 'Overall',
}

function FocalSupplierTrendChart({
  supplierId,
  accent,
  metric,
  onMetric,
  hideMetricSelect,
}: {
  supplierId: string | null
  accent: string
  metric: SnapshotMetric
  onMetric?: (m: SnapshotMetric) => void
  hideMetricSelect?: boolean
}) {
  const [points, setPoints] = useState<
    {
      captured_at?: string
      overall_score?: number | null
      performance_score?: number | null
      financial_score?: number | null
      geo_score?: number | null
      dependency_score?: number | null
    }[]
  >([])

  useEffect(() => {
    if (!supplierId) {
      setPoints([])
      return
    }
    let cancel = false
    axios
      .post<{ result?: { points?: typeof points } }>('/api/metrics/query', {
        query: 'supplier_snapshot_series',
        params: { supplier_id: supplierId, limit: 56 },
      })
      .then((r) => {
        if (!cancel) setPoints(r.data.result?.points ?? [])
      })
      .catch(() => {
        if (!cancel) setPoints([])
      })
    return () => {
      cancel = true
    }
  }, [supplierId])

  const chartData = useMemo(() => {
    const chrono = [...points].reverse()
    return chrono.map((p) => ({
      t: (p.captured_at || '').slice(5, 16).replace('T', ' '),
      v: (p[metric] ?? null) as number | null,
    }))
  }, [points, metric])

  const hasData = chartData.some((d) => d.v != null && !Number.isNaN(Number(d.v)))

  return (
    <div className="mt-2 space-y-2">
      {hideMetricSelect ? (
        <p className="text-[9px] font-bold uppercase tracking-wider text-slate-500">
          Supplier trend · {METRIC_LABEL[metric]} (snapshots)
        </p>
      ) : (
        <label className="flex flex-col gap-1">
          <span className="text-[9px] font-bold uppercase tracking-wider text-slate-500">Trend metric</span>
          <select
            value={metric}
            onChange={(e) => onMetric?.(e.target.value as SnapshotMetric)}
            className="h-9 w-full rounded-lg border border-slate-200 bg-white px-2 text-[11px] font-medium text-slate-800"
          >
            {METRIC_OPTIONS.map((o) => (
              <option key={o.key} value={o.key}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="h-[160px] w-full">
        {supplierId && hasData ? (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chartData} margin={{ top: 4, right: 8, left: -18, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="t" tick={{ fontSize: 8 }} interval="preserveStartEnd" />
              <YAxis domain={[0, 100]} tick={{ fontSize: 8 }} width={28} />
              <Tooltip />
              <Line type="monotone" dataKey="v" name="Score" stroke={accent} strokeWidth={2} dot={false} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        ) : (
          <div className="flex h-full items-center justify-center rounded-lg bg-slate-50 px-2 text-center text-[10px] text-slate-500">
            {supplierId
              ? 'No snapshot history for this supplier yet — run Refresh data to store points.'
              : 'Select a supplier in filters to see trends.'}
          </div>
        )}
      </div>
    </div>
  )
}

// Suppress unused-variable lint — kept for future use
void FocalSupplierTrendChart
void METRIC_OPTIONS
void METRIC_LABEL

/* ── Portfolio trend chart ────────────────────────────────── */

type TrendMetricKey = 'avg_overall' | 'avg_performance' | 'avg_financial' | 'avg_geo' | 'avg_dependency'

/** Sync with analytics/config/po_analytics_rules.json → performance_score.risk_levels.CRITICAL.min */
const OPERATIONAL_CRITICAL_MIN = 32

function PortfolioTrendChart({
  metricKey,
  accent,
  refreshKey,
  compareMetricKey,
  compareName,
  primaryName,
  referenceLineY,
  referenceLineLabel,
  subtitle,
}: {
  metricKey: TrendMetricKey
  accent: string
  refreshKey?: number
  /** Second line from the same snapshot series (e.g. avg overall vs avg operational). */
  compareMetricKey?: TrendMetricKey
  compareName?: string
  primaryName?: string
  referenceLineY?: number
  referenceLineLabel?: string
  subtitle?: string
}) {
  const [points, setPoints] = useState<Record<string, unknown>[]>([])

  useEffect(() => {
    let cancel = false
    axios
      .post<{ result?: { points?: Record<string, unknown>[] } }>('/api/metrics/query', {
        query: 'snapshot_portfolio_trend',
        params: { limit: 30 },
      })
      .then((r) => {
        if (!cancel) setPoints(r.data.result?.points ?? [])
      })
      .catch(() => {
        if (!cancel) setPoints([])
      })
    return () => { cancel = true }
  }, [refreshKey])

  const chartData = useMemo(() => {
    return [...points].reverse().map((p) => {
      const row: Record<string, string | number | null> = {
        t: String(p.captured_at || '').slice(5, 16).replace('T', ' '),
        v: typeof p[metricKey] === 'number' ? Number((p[metricKey] as number).toFixed(1)) : null,
      }
      if (compareMetricKey) {
        row.v2 = typeof p[compareMetricKey] === 'number' ? Number((p[compareMetricKey] as number).toFixed(1)) : null
      }
      return row
    })
  }, [points, metricKey, compareMetricKey])

  const hasData = chartData.some((d) => d.v != null || (compareMetricKey && d.v2 != null))

  const title = subtitle ?? 'Portfolio trend'

  return (
    <div className="mt-2">
      <p className="mb-1 text-[9px] font-bold uppercase tracking-wider text-slate-500">{title}</p>
      <div className="h-[120px] w-full">
        {hasData ? (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chartData} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="t" tick={{ fontSize: 7 }} interval="preserveStartEnd" />
              <YAxis domain={[0, 100]} tick={{ fontSize: 8 }} width={28} />
              <Tooltip />
              {referenceLineY != null ? (
                <ReferenceLine
                  y={referenceLineY}
                  stroke="#fda4af"
                  strokeDasharray="4 4"
                  label={{ value: referenceLineLabel ?? '', fill: '#be123c', fontSize: 8 }}
                />
              ) : null}
              <Line
                type="monotone"
                dataKey="v"
                name={primaryName ?? 'Avg score'}
                stroke={accent}
                strokeWidth={2}
                dot={false}
                connectNulls
              />
              {compareMetricKey ? (
                <Line
                  type="monotone"
                  dataKey="v2"
                  name={compareName ?? 'Compare'}
                  stroke="#94a3b8"
                  strokeWidth={1.5}
                  strokeDasharray="4 3"
                  dot={false}
                  connectNulls
                />
              ) : null}
              <Legend wrapperStyle={{ fontSize: 9 }} />
            </LineChart>
          </ResponsiveContainer>
        ) : (
          <div className="flex h-full items-center justify-center rounded-lg bg-slate-50 px-2 text-center text-[10px] text-slate-500">
            No portfolio snapshots yet — click Refresh data to store points over time.
          </div>
        )}
      </div>
    </div>
  )
}

type PoMonthlyPoint = {
  period: string
  avg_delivery_delay_days: number | null
  avg_quality_score: number | null
  avg_fill_rate_pct: number | null
  avg_rejection_rate_pct: number | null
  po_line_count: number
}

/** Monthly rollups from Processed_data/po_data.csv (same source as operational scoring). */
function PoOperationalMonthlyTrendChart({ refreshKey }: { refreshKey?: number }) {
  const [payload, setPayload] = useState<{
    points: PoMonthlyPoint[]
    note?: string
    bucket?: string
  }>({ points: [] })

  useEffect(() => {
    let cancel = false
    axios
      .post<{
        result?: {
          points?: PoMonthlyPoint[]
          note?: string
          bucket?: string
        }
      }>('/api/metrics/query', {
        query: 'po_operational_monthly_trend',
        params: { limit_months: 24 },
      })
      .then((r) => {
        if (!cancel) {
          setPayload({
            points: (r.data.result?.points as PoMonthlyPoint[]) ?? [],
            note: r.data.result?.note,
            bucket: r.data.result?.bucket,
          })
        }
      })
      .catch(() => {
        if (!cancel) setPayload({ points: [] })
      })
    return () => {
      cancel = true
    }
  }, [refreshKey])

  const chartData = useMemo(() => payload.points, [payload.points])
  const hasData = chartData.length > 0

  return (
    <div className="mt-2">
      <p className="mb-1 text-[9px] font-bold uppercase tracking-wider text-slate-500">
        PO history trend · by month of arrival
      </p>
      <p className="mb-1 text-[9px] leading-snug text-slate-400">
        Averages across PO lines: delay (days vs due), quality score, fill %, rejection % — from{' '}
        <span className="font-mono">Processed_data/po_data.csv</span>
        {payload.bucket ? ` (${payload.bucket.replaceAll('_', ' ')})` : ''}.
      </p>
      <div className="h-[200px] w-full">
        {hasData ? (
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={chartData} margin={{ top: 4, right: 8, left: -14, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="period" tick={{ fontSize: 8 }} interval="preserveStartEnd" />
              <YAxis
                yAxisId="delay"
                tick={{ fontSize: 8 }}
                width={36}
                label={{ value: 'Days', angle: -90, position: 'insideLeft', fontSize: 9, fill: '#64748b' }}
              />
              <YAxis
                yAxisId="pct"
                orientation="right"
                domain={[0, 100]}
                tick={{ fontSize: 8 }}
                width={32}
                label={{
                  value: '% / score',
                  angle: 90,
                  position: 'insideRight',
                  fontSize: 9,
                  fill: '#64748b',
                }}
              />
              <Tooltip contentStyle={{ fontSize: 10 }} labelFormatter={(label) => `Month ${label}`} />
              <Legend wrapperStyle={{ fontSize: 9 }} />
              <Line
                yAxisId="delay"
                type="monotone"
                dataKey="avg_delivery_delay_days"
                name="Avg delay (days)"
                stroke="#059669"
                strokeWidth={2}
                dot={false}
                connectNulls
              />
              <Line
                yAxisId="pct"
                type="monotone"
                dataKey="avg_quality_score"
                name="Avg quality"
                stroke="#2563eb"
                strokeWidth={1.5}
                dot={false}
                connectNulls
              />
              <Line
                yAxisId="pct"
                type="monotone"
                dataKey="avg_fill_rate_pct"
                name="Avg fill %"
                stroke="#0891b2"
                strokeWidth={1.5}
                strokeDasharray="4 3"
                dot={false}
                connectNulls
              />
              <Line
                yAxisId="pct"
                type="monotone"
                dataKey="avg_rejection_rate_pct"
                name="Avg rejection %"
                stroke="#dc2626"
                strokeWidth={1.5}
                strokeDasharray="3 3"
                dot={false}
                connectNulls
              />
            </ComposedChart>
          </ResponsiveContainer>
        ) : (
          <div className="flex h-full items-center justify-center rounded-lg bg-slate-50 px-2 text-center text-[10px] text-slate-500">
            {payload.note ??
              'No monthly PO aggregates yet — ensure Processed_data/po_data.csv exists and rows have arrival_date.'}
          </div>
        )}
      </div>
    </div>
  )
}

/* ── Main component ───────────────────────────────────────── */

export default function OverviewRiskColumns({
  filtered,
  methodology,
  focalSupplierId: _focalSupplierId,
  rowById: _rowById,
  trendRefreshKey,
}: {
  filtered: SupplierRow[]
  methodology: Record<string, unknown> | null
  focalSupplierId: string | null
  rowById: Map<string, SupplierRow>
  trendRefreshKey?: number
}) {
  void _focalSupplierId
  void _rowById

  const countryAgg = useMemo(() => buildCountryAggregates(filtered), [filtered])

  const perf = methodology?.performance as Record<string, unknown> | undefined
  const fin = methodology?.financial as Record<string, unknown> | undefined
  const geo = methodology?.geopolitical as Record<string, unknown> | undefined
  const dep = methodology?.dependency as Record<string, unknown> | undefined

  const distGeo = pillarLevelDistributionFinGeo(filtered, 'geopolitical_risk_level', 'geopolitical_risk_score', 'geopolitical')
  const distPerf = levelDistribution(filtered, 'performance_risk_level')
  const distDep = levelDistribution(filtered, 'dependency_risk_level')
  const distFin = pillarLevelDistributionFinGeo(filtered, 'financial_risk_level', 'financial_risk_score', 'financial')

  const perfKpis = useMemo(
    () =>
      aggregateComponentAverages(filtered, 'perf_components', [
        { key: 'delivery_risk', label: 'Delivery' },
        { key: 'quality_risk', label: 'Quality' },
        { key: 'fill_rate_risk', label: 'Fill rate' },
        { key: 'rejection_risk', label: 'Rejection' },
      ]),
    [filtered],
  )
  const depKpis = useMemo(
    () =>
      aggregateComponentAverages(filtered, 'dep_components', [
        { key: 'spend_concentration_risk', label: 'Spend conc.' },
        { key: 'material_single_source_risk', label: 'Single src.' },
        { key: 'geographic_concentration_risk', label: 'Geo conc.' },
        { key: 'spend_volatility_risk', label: 'Volatility' },
        { key: 'lead_time_risk', label: 'Lead time' },
      ]),
    [filtered],
  )
  const finKpis = useMemo(
    () =>
      aggregateComponentAverages(filtered, 'fin_components', [
        { key: 'debt_risk', label: 'Debt' },
        { key: 'liquidity_risk', label: 'Liquidity' },
        { key: 'profitability_risk', label: 'Profitability' },
        { key: 'volatility_risk', label: 'Volatility' },
        { key: 'market_trend_risk', label: 'Market trend' },
        { key: 'news_sentiment_risk', label: 'News sentiment' },
      ]),
    [filtered],
  )
  const geoKpis = useMemo(
    () =>
      aggregateComponentAverages(filtered, 'geo_components', [
        { key: 'weather_severity_risk', label: 'Weather' },
        { key: 'earthquake_risk', label: 'Earthquake' },
        { key: 'disaster_alert_risk', label: 'Disasters' },
        { key: 'news_sentiment_risk', label: 'War' },
      ]),
    [filtered],
  )

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-4 xl:gap-3 2xl:gap-4">
      {/* ── Geopolitical ─────────────────────────────────── */}
      <div className={PILLAR_BOX} style={{ borderTopWidth: 3, borderTopColor: ACCENT.geo }}>
        <div className="mb-2 flex items-start gap-2">
          <span
            className="mt-1 h-8 w-1 shrink-0 rounded-full"
            style={{ backgroundColor: ACCENT.geo }}
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-bold uppercase tracking-wide text-slate-800">Geopolitical risk</h3>
            <p className="text-[10px] text-slate-500">Model weight {modelWeight(geo)}</p>
          </div>
        </div>

        <PillarSummaryVisual
          avgScore={avgScore(filtered, 'geopolitical_risk_score')}
          dist={distGeo}
          color={ACCENT.geo}
          label="Geopolitical"
          topKpis={geoKpis}
        />

        <p className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-slate-500">KPIs</p>
        <div className="mb-2 space-y-1.5">
          {geoKpis.length ? (
            geoKpis.map((k) => (
              <KpiBarRow key={k.key} label={k.label} value={k.value} accent={ACCENT.geo} />
            ))
          ) : (
            <p className="text-[11px] text-slate-400">No geo sub-scores in batch data.</p>
          )}
        </div>

        <div className="h-[220px] w-full overflow-hidden rounded-xl border border-slate-100 bg-slate-50">
          <Suspense
            fallback={<div className="flex h-full items-center justify-center text-sm text-slate-400">Loading map…</div>}
          >
            <RiskMap data={countryAgg} highlight="" mapMetric="geopolitical" height={220} />
          </Suspense>
        </div>

        <PortfolioTrendChart metricKey="avg_geo" accent={ACCENT.geo} refreshKey={trendRefreshKey} />
        <PillarInsight pillar="geopolitical">{narrativeGeo(filtered)}</PillarInsight>
        <PillarLink to="/analysis?pillar=geopolitical" />
      </div>

      {/* ── Operational ──────────────────────────────────── */}
      <div className={PILLAR_BOX} style={{ borderTopWidth: 3, borderTopColor: ACCENT.op }}>
        <div className="mb-2 flex items-start gap-2">
          <span
            className="mt-1 h-8 w-1 shrink-0 rounded-full"
            style={{ backgroundColor: ACCENT.op }}
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-bold uppercase tracking-wide text-slate-800">Operational risk</h3>
            <p className="text-[10px] text-slate-500">Model weight {modelWeight(perf)}</p>
          </div>
        </div>

        <PillarSummaryVisual
          avgScore={avgScore(filtered, 'performance_risk_score')}
          dist={distPerf}
          color={ACCENT.op}
          label="Operational"
          topKpis={perfKpis}
        />

        <p className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-slate-500">KPIs</p>
        <div className="mb-2 space-y-1.5">
          {perfKpis.length ? (
            perfKpis.map((k) => (
              <KpiBarRow key={k.key} label={k.label} value={k.value} accent={ACCENT.op} />
            ))
          ) : (
            <p className="text-[11px] text-slate-400">No PO sub-scores.</p>
          )}
        </div>

        <PoOperationalMonthlyTrendChart refreshKey={trendRefreshKey} />

        <PortfolioTrendChart
          metricKey="avg_performance"
          accent={ACCENT.op}
          refreshKey={trendRefreshKey}
          compareMetricKey="avg_overall"
          primaryName="Avg operational"
          compareName="Avg overall"
          referenceLineY={OPERATIONAL_CRITICAL_MIN}
          referenceLineLabel={`Op. CRIT ≥${OPERATIONAL_CRITICAL_MIN}`}
          subtitle="Portfolio trend · operational vs overall"
        />
        <PillarInsight pillar="operational">{narrativePerformance(filtered)}</PillarInsight>
        <PillarLink to="/analysis?pillar=operational" />
      </div>

      {/* ── Financial ────────────────────────────────────── */}
      <div className={PILLAR_BOX} style={{ borderTopWidth: 3, borderTopColor: ACCENT.fin }}>
        <div className="mb-2 flex items-start gap-2">
          <span
            className="mt-1 h-8 w-1 shrink-0 rounded-full"
            style={{ backgroundColor: ACCENT.fin }}
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-bold uppercase tracking-wide text-slate-800">Financial risk</h3>
            <p className="text-[10px] text-slate-500">Model weight {modelWeight(fin)}</p>
          </div>
        </div>

        <PillarSummaryVisual
          avgScore={avgScore(filtered, 'financial_risk_score')}
          dist={distFin}
          color={ACCENT.fin}
          label="Financial"
          topKpis={finKpis}
        />

        <p className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-slate-500">KPIs</p>
        <div className="mb-2 space-y-1.5">
          {finKpis.length ? (
            finKpis.map((k) => (
              <KpiBarRow key={k.key} label={k.label} value={k.value} accent={ACCENT.fin} />
            ))
          ) : (
            <p className="text-[11px] text-slate-400">No financial sub-scores in batch data.</p>
          )}
        </div>

        <TopSuppliersList
          rows={filtered}
          scoreKey="financial_risk_score"
          levelKey="financial_risk_level"
          color={ACCENT.fin}
          title="Top financially stressed"
        />

        <PortfolioTrendChart metricKey="avg_financial" accent={ACCENT.fin} refreshKey={trendRefreshKey} />
        <PillarInsight pillar="financial">{narrativeFinancial(filtered)}</PillarInsight>
        <PillarLink to="/analysis?pillar=financial" />
      </div>

      {/* ── Dependency ───────────────────────────────────── */}
      <div className={PILLAR_BOX} style={{ borderTopWidth: 3, borderTopColor: ACCENT.dep }}>
        <div className="mb-2 flex items-start gap-2">
          <span
            className="mt-1 h-8 w-1 shrink-0 rounded-full"
            style={{ backgroundColor: ACCENT.dep }}
            aria-hidden
          />
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-bold uppercase tracking-wide text-slate-800">Dependency risk</h3>
            <p className="text-[10px] text-slate-500">Model weight {modelWeight(dep)}</p>
          </div>
        </div>

        <PillarSummaryVisual
          avgScore={avgScore(filtered, 'dependency_risk_score')}
          dist={distDep}
          color={ACCENT.dep}
          label="Dependency"
          topKpis={depKpis}
        />

        <p className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-slate-500">KPIs</p>
        <div className="mb-2 space-y-1.5">
          {depKpis.map((k) => (
            <KpiBarRow key={k.key} label={k.label} value={k.value} accent={ACCENT.dep} />
          ))}
        </div>

        <TopSuppliersList
          rows={filtered}
          scoreKey="dependency_risk_score"
          levelKey="dependency_risk_level"
          color={ACCENT.dep}
          title="Most dependent suppliers"
        />

        <PortfolioTrendChart metricKey="avg_dependency" accent={ACCENT.dep} refreshKey={trendRefreshKey} />
        <PillarInsight pillar="dependency">{narrativeDependency(filtered)}</PillarInsight>
        <PillarLink to="/analysis?pillar=dependency" />
      </div>
    </div>
  )
}
