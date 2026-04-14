import { useCallback, useEffect, useState } from 'react'
import axios from 'axios'
import type { AlertRecord } from '../../types/api'
import type { SupplierRow } from '../../types/overview'

function normOverallLv(row: SupplierRow | undefined): string {
  if (!row) return ''
  const s = String(row.overall_risk_level ?? '').trim().toUpperCase()
  if (s === 'CRITICAL') return 'CRITICAL'
  return ''
}

function severityLabel(sev: string | null): string {
  const s = (sev || '').trim().toUpperCase()
  if (s === 'CRITICAL' || s === 'HIGH') return s
  if (!s) return 'ALERT'
  return s
}

function severityBadge(sev: string | null): string {
  const s = (sev || '').toLowerCase()
  if (s === 'critical') return 'bg-rose-100 text-rose-800'
  if (s === 'high') return 'bg-amber-100 text-amber-900'
  return 'bg-slate-100 text-slate-700'
}

function relTime(iso: string | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const sec = Math.max(0, (Date.now() - d.getTime()) / 1000)
  if (sec < 60) return 'just now'
  if (sec < 3600) return `${Math.floor(sec / 60)}m ago`
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`
  return `${Math.floor(sec / 86400)}d ago`
}

function shortWhen(iso: string | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' })
}

function numOrUndef(v: unknown): number | undefined {
  if (typeof v === 'number' && !Number.isNaN(v)) return v
  if (v != null && typeof v !== 'object' && !Number.isNaN(Number(v))) return Number(v)
  return undefined
}

function parseRiskContext(raw: string | null): Record<string, unknown> | null {
  if (!raw?.trim()) return null
  try { return JSON.parse(raw) as Record<string, unknown> } catch { return null }
}

function riskScoreDisplay(a: AlertRecord): string | null {
  // Match overview / Alternates panel: raw overall risk from batch merge.
  // priority_score is trend-adjusted (risk × factor) for queue ranking only — do not show as "risk score".
  const raw = a.priority_risk_score
  if (raw != null && !Number.isNaN(Number(raw))) return Number(raw).toFixed(1)
  if (a.priority_score == null || Number.isNaN(Number(a.priority_score))) return null
  return Number(a.priority_score).toFixed(1)
}

export default function AlertsRail({
  refreshKey,
  openCount,
  supplierRowsById,
  onlyForOverallCriticalSuppliers,
  /** ISO from overview meta — risk scores shown match this refresh (same as “Last updated”). */
  riskDataAsOfIso,
}: {
  refreshKey?: number
  openCount?: number
  supplierRowsById?: Map<string, SupplierRow>
  onlyForOverallCriticalSuppliers?: boolean
  riskDataAsOfIso?: string
}) {
  const [alerts, setAlerts] = useState<AlertRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [expandedId, setExpandedId] = useState<number | null>(null)
  const [, setTimeTick] = useState(0)

  useEffect(() => {
    const t = setInterval(() => setTimeTick((x) => x + 1), 30000)
    return () => clearInterval(t)
  }, [])

  useEffect(() => {
    let cancel = false
    queueMicrotask(() => { if (!cancel) setLoading(true) })
    axios
      .get<{ alerts: AlertRecord[] }>(
        '/api/alerts?status=open&limit=10000&include_priority=1&severity=critical',
      )
      .then((r) => {
        if (cancel) return
        let list = r.data.alerts ?? []
        if (onlyForOverallCriticalSuppliers && supplierRowsById?.size) {
          list = list.filter((a) => {
            const sid = String(a.supplier_id || '').trim()
            if (!sid) return false
            return normOverallLv(supplierRowsById.get(sid)) === 'CRITICAL'
          })
        }
        list.sort((a, b) => {
          const pa = a.priority_score != null && !Number.isNaN(Number(a.priority_score)) ? Number(a.priority_score) : -1
          const pb = b.priority_score != null && !Number.isNaN(Number(b.priority_score)) ? Number(b.priority_score) : -1
          return pb - pa
        })
        setAlerts(list)
        setExpandedId((cur) => (cur != null && !list.some((x) => x.id === cur) ? null : cur))
      })
      .catch(() => { if (!cancel) setAlerts([]) })
      .finally(() => { if (!cancel) setLoading(false) })
    return () => { cancel = true }
  }, [refreshKey, onlyForOverallCriticalSuppliers, supplierRowsById])

  void openCount

  return (
    <section
      id="critical-alerts"
      className="scroll-mt-4 rounded-2xl border border-slate-200/90 bg-white shadow-[0_4px_24px_rgba(15,23,42,0.06)] overflow-hidden"
    >
      <div className="flex items-center gap-3 border-b border-slate-100 px-5 py-4">
        <h2 className="text-xs font-bold uppercase tracking-[0.18em] text-slate-800">Alerts</h2>
        <span className="inline-flex min-h-5 min-w-5 items-center justify-center rounded-full bg-rose-600 px-1.5 text-[10px] font-bold tabular-nums text-white">
          {loading ? '—' : alerts.length}
        </span>
      </div>

      {loading ? (
        <div className="px-5 py-8 text-center text-sm text-slate-400">Loading…</div>
      ) : alerts.length === 0 ? (
        <div className="px-5 py-8 text-center text-sm text-slate-400">No critical alerts.</div>
      ) : (
        <div className="max-h-[420px] overflow-y-auto scrollbar-thin">
          <table className="w-full text-left text-sm">
            <thead className="sticky top-0 z-10 bg-slate-50/95 backdrop-blur-sm">
              <tr className="border-b border-slate-100 text-[10px] font-bold uppercase tracking-wider text-slate-500">
                <th className="py-2.5 pl-5 pr-2">Supplier</th>
                <th className="px-2 py-2.5">Severity</th>
                <th className="px-2 py-2.5">Risk Score</th>
                <th className="px-2 py-2.5 pr-5" title="Relative time since last portfolio refresh (updates every 30s)">
                  Updated
                </th>
              </tr>
            </thead>
            <tbody>
              {alerts.map((a) => {
                const isExpanded = expandedId === a.id
                const sid = String(a.supplier_id || '').trim()
                return (
                  <AlertTableRow
                    key={a.public_id || String(a.id)}
                    alert={a}
                    isExpanded={isExpanded}
                    onToggle={() => setExpandedId(isExpanded ? null : a.id)}
                    riskDataAsOfIso={riskDataAsOfIso}
                    supplierRow={sid ? supplierRowsById?.get(sid) : undefined}
                  />
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}


function AlertTableRow({
  alert: a,
  isExpanded,
  onToggle,
  riskDataAsOfIso,
  supplierRow,
}: {
  alert: AlertRecord
  isExpanded: boolean
  onToggle: () => void
  riskDataAsOfIso?: string
  supplierRow?: SupplierRow
}) {
  const score = riskScoreDisplay(a)
  const label = severityLabel(a.severity)
  const badge = severityBadge(a.severity)
  const ctx = parseRiskContext(a.risk_context_json)

  const driverLabel = ctx?.primary_risk_driver ? String(ctx.primary_risk_driver) : null
  const supplierName = String(a.title || '').replace(/^(CRITICAL|AUTO|MANUAL):?\s*/i, '').trim()
  const riskFresh = riskDataAsOfIso?.trim()
    ? relTime(riskDataAsOfIso)
    : '—'
  const tip = [
    riskDataAsOfIso?.trim()
      ? `Portfolio risk data refreshed ${relTime(riskDataAsOfIso)} (${shortWhen(riskDataAsOfIso) || riskDataAsOfIso}).`
      : '',
    a.created_at ? `Alert opened: ${relTime(a.created_at)} (${shortWhen(a.created_at) || '—'}).` : '',
    a.alert_type ? `Type: ${a.alert_type}.` : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <>
      <tr
        onClick={onToggle}
        className={`cursor-pointer border-b border-slate-50 transition-colors hover:bg-slate-50 ${isExpanded ? 'bg-slate-50/80' : ''}`}
      >
        <td className="py-3 pl-5 pr-2">
          <p className="font-mono text-xs font-semibold text-slate-900">{a.supplier_id || '—'}</p>
          <p className="mt-0.5 text-[11px] leading-tight text-slate-500 line-clamp-1">{supplierName || 'Alert'}</p>
        </td>
        <td className="px-2 py-3">
          <span className={`inline-block rounded px-1.5 py-0.5 text-[9px] font-bold uppercase ${badge}`}>{label}</span>
        </td>
        <td className="px-2 py-3 text-xs font-semibold tabular-nums text-slate-800">{score ?? '—'}</td>
        <td className="px-2 py-3 pr-5 text-[11px] text-slate-600" title={tip || undefined}>
          {riskFresh}
        </td>
      </tr>
      {isExpanded && (
        <tr>
          <td colSpan={4} className="border-b border-slate-100 bg-slate-50/60 px-5 py-4">
            <AlertExpandedContent alert={a} ctx={ctx} driverLabel={driverLabel} supplierRow={supplierRow} />
          </td>
        </tr>
      )}
    </>
  )
}


function PillarBar({ label, score, level }: { label: string; score: number; level: string }) {
  const barColor = level === 'CRITICAL' ? 'bg-rose-500' : level === 'HIGH' ? 'bg-amber-500' : level === 'MEDIUM' ? 'bg-yellow-400' : 'bg-emerald-500'
  const textColor = level === 'CRITICAL' ? 'text-rose-700' : level === 'HIGH' ? 'text-amber-700' : level === 'MEDIUM' ? 'text-yellow-700' : 'text-emerald-700'

  return (
    <div className="flex items-center gap-2">
      <span className="w-24 text-[11px] text-slate-600 shrink-0">{label}</span>
      <div className="flex-1 h-2.5 bg-slate-100 rounded-full overflow-hidden">
        <div className={`h-full rounded-full ${barColor}`} style={{ width: `${Math.min(score, 100)}%` }} />
      </div>
      <span className={`w-8 text-right text-[11px] font-bold tabular-nums ${textColor}`}>{score.toFixed(0)}</span>
      <span className={`text-[8px] font-bold uppercase px-1 py-0.5 rounded ${
        level === 'CRITICAL' ? 'bg-rose-100 text-rose-700' :
        level === 'HIGH' ? 'bg-amber-100 text-amber-800' :
        level === 'MEDIUM' ? 'bg-yellow-100 text-yellow-800' :
        'bg-emerald-100 text-emerald-700'
      }`}>{level}</span>
    </div>
  )
}


function AlertExpandedContent({
  alert: a,
  ctx,
  driverLabel,
  supplierRow,
}: {
  alert: AlertRecord
  ctx: Record<string, unknown> | null
  driverLabel: string | null
  supplierRow?: SupplierRow
}) {
  const [narrative, setNarrative] = useState<string | null>(null)
  const [narrativeLoading, setNarrativeLoading] = useState(false)

  useEffect(() => {
    setNarrative(null)
  }, [a.id, a.supplier_id, supplierRow?.overall_risk_score, supplierRow?.financial_risk_score])

  const fetchNarrative = useCallback(() => {
    if (narrative || narrativeLoading || !ctx) return
    setNarrativeLoading(true)
    const live = supplierRow
      ? {
          overall_risk_score: numOrUndef(supplierRow.overall_risk_score),
          financial_risk_score: numOrUndef(supplierRow.financial_risk_score),
          geopolitical_risk_score: numOrUndef(supplierRow.geopolitical_risk_score),
          performance_risk_score: numOrUndef(supplierRow.performance_risk_score),
          dependency_risk_score: numOrUndef(supplierRow.dependency_risk_score),
          spend_share_pct: numOrUndef(supplierRow.spend_share_pct),
          overall_risk_level: supplierRow.overall_risk_level,
        }
      : undefined
    axios
      .post<{ narrative: string }>('/api/ai/synthesize/alert', {
        risk_context: ctx,
        supplier_id: a.supplier_id,
        supplier_name: a.title?.replace(/^(CRITICAL|AUTO|MANUAL):?\s*/i, '').trim(),
        live_overview: live,
      })
      .then((r) => setNarrative(r.data.narrative))
      .catch(() => setNarrative(null))
      .finally(() => setNarrativeLoading(false))
  }, [a.supplier_id, a.title, ctx, narrative, narrativeLoading, supplierRow])

  useEffect(() => { fetchNarrative() }, [fetchNarrative])

  const variables = (ctx?.variables || ctx?.scores_at_alert || {}) as Record<string, number>
  const levels = (ctx?.risk_levels || {}) as Record<string, string>
  const breakdown = (ctx?.pillar_breakdown || {}) as Record<string, number>
  const trendDir = ctx?.trend_direction ? String(ctx.trend_direction) : null
  const trendChange = typeof ctx?.trend_risk_change === 'number' ? ctx.trend_risk_change as number : null
  const overall =
    numOrUndef(supplierRow?.overall_risk_score) ??
    numOrUndef(variables.overall)

  const liveBreakdown = supplierRow
    ? {
        performance: numOrUndef(supplierRow.performance_risk_score),
        financial: numOrUndef(supplierRow.financial_risk_score),
        geo: numOrUndef(supplierRow.geopolitical_risk_score),
        dependency: numOrUndef(supplierRow.dependency_risk_score),
      }
    : null

  const pillarData = [
    { label: 'Dependency', key: 'dependency', levelKey: 'dependency' },
    { label: 'Financial', key: 'financial', levelKey: 'financial' },
    { label: 'Performance', key: 'performance', levelKey: 'performance' },
    { label: 'Geopolitical', key: 'geo', levelKey: 'geopolitical' },
  ]
    .map((p) => {
      const liveScore = liveBreakdown ? liveBreakdown[p.key as keyof typeof liveBreakdown] : undefined
      const snapScore = breakdown[p.key] ?? variables[p.key]
      const score = typeof liveScore === 'number' ? liveScore : snapScore ?? null
      return {
        ...p,
        score,
        level: (levels[p.levelKey] || levels[p.key] || '').toUpperCase(),
        live: typeof liveScore === 'number',
      }
    })
    .filter((p) => p.score !== null)
    .sort((a, b) => (b.score ?? 0) - (a.score ?? 0))

  const spend = numOrUndef(supplierRow?.spend_share_pct)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">Role</span>
        <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-[10px] font-semibold text-white">
          Senior Strategic Risk Analyst
        </span>
        {a.alert_type && (
          <span className="text-[10px] rounded-full border border-slate-200 bg-white px-2 py-0.5 font-medium text-slate-600">
            {a.alert_type}
          </span>
        )}
      </div>
      {a.body?.trim() && (
        <p className="text-xs leading-relaxed text-slate-600 border-l-2 border-rose-200 pl-3">
          {a.body}
        </p>
      )}
      {/* Why this alert */}
      <div>
        <div className="flex items-center gap-2 mb-2">
          <span className="text-[10px] font-bold uppercase tracking-wider text-rose-600">Why this alert?</span>
          {driverLabel && (
            <span className="text-[10px] rounded-full bg-rose-50 px-2 py-0.5 font-semibold text-rose-700">
              Driven by {driverLabel}
            </span>
          )}
        </div>

        {narrativeLoading ? (
          <div className="flex items-center gap-2 py-2">
            <div className="h-3 w-3 animate-spin rounded-full border-2 border-slate-200 border-t-rose-400" />
            <span className="text-xs text-slate-400">Generating explanation…</span>
          </div>
        ) : narrative ? (
          <div className="rounded-lg border border-slate-100 bg-white p-3">
            <p className="text-sm leading-relaxed text-slate-700 whitespace-pre-line">{narrative}</p>
          </div>
        ) : (
          <p className="text-sm text-slate-600">
            {a.supplier_id} breached the critical risk threshold
            {overall != null ? ` with an overall score of ${overall.toFixed(1)}/100` : ''}.
            {driverLabel ? ` The primary driver is ${driverLabel} risk.` : ''}
          </p>
        )}
      </div>

      {/* Pillar breakdown visual */}
      {pillarData.length > 0 && (
        <div>
          <p className="text-[10px] font-bold uppercase tracking-wider text-slate-500 mb-2">
            Risk breakdown {supplierRow ? '(live portfolio refresh)' : '(from alert snapshot)'}
          </p>
          <div className="space-y-2">
            {pillarData.map((p) => (
              <PillarBar key={p.key} label={p.label} score={p.score!} level={p.level || 'MEDIUM'} />
            ))}
          </div>
          {overall != null && (
            <div className="mt-2 flex items-center gap-2 pt-2 border-t border-slate-100">
              <span className="text-[11px] font-semibold text-slate-700">Overall</span>
              <span className="text-sm font-bold tabular-nums text-slate-900">{overall.toFixed(1)}/100</span>
              {trendDir && trendDir !== 'unknown' && (
                <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded-full ${
                  trendDir === 'improving' ? 'bg-emerald-50 text-emerald-700' :
                  trendDir === 'worsening' ? 'bg-rose-50 text-rose-700' :
                  'bg-slate-100 text-slate-600'
                }`}>
                  {trendDir === 'improving' ? '↓ Improving' : trendDir === 'worsening' ? '↑ Worsening' : '→ Stable'}
                  {trendChange != null && trendChange !== 0 ? ` (${trendChange > 0 ? '+' : ''}${trendChange.toFixed(1)})` : ''}
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {/* Loss / exposure */}
      <div className="rounded-lg border border-amber-100 bg-amber-50/50 px-3 py-2.5">
        <p className="text-[10px] font-bold uppercase tracking-wider text-amber-800 mb-1">If unaddressed</p>
        <p className="text-xs leading-relaxed text-slate-700">
          {spend != null
            ? `Roughly ${spend.toFixed(1)}% of spend in the current filtered view is tied to this supplier. Sustained failure could idle dependent production until alternates are qualified.`
            : 'Sustained critical supplier failure typically causes line stoppage, expedite costs, and revenue-at-risk until mitigation or alternate sourcing is in place.'}
        </p>
      </div>

      {/* Action button */}
      {a.supplier_id?.trim() && (
        <a
          href="#alternate-suppliers"
          onClick={(e) => {
            e.preventDefault()
            document.getElementById('alternate-suppliers')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          }}
          className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-[11px] font-semibold text-white shadow-sm hover:bg-indigo-500 transition"
        >
          View alternates for {a.supplier_id} →
        </a>
      )}
    </div>
  )
}
