import { useEffect, useMemo, useState, startTransition } from 'react'
import { useLocation } from 'react-router-dom'
import axios from 'axios'
import AlertsRail from '../components/overview/AlertsRail'
import CriticalAlternatesPanel from '../components/overview/CriticalAlternatesPanel'
import OverviewRiskColumns from '../components/overview/OverviewRiskColumns'
import RiskDimensionSummaryCards from '../components/overview/RiskDimensionSummaryCards'
import { avgScore, levelDistribution } from '../components/overview/insightDashboardUtils'
import type { AlertRecord } from '../types/api'
import type { CascadeResponse, OverviewResponse, SupplierRow } from '../types/overview'

function strEq(a: unknown, b: string): boolean {
  return String(a ?? '').trim() === String(b).trim()
}

export default function LandingTab({
  overview,
  openAlertCount = 0,
  onRefreshOverview,
  onAlertScanScopeChange,
  refreshing = false,
  refreshedAtLabel = '—',
  refreshScopeHint,
  alertsRefreshKey = 0,
}: {
  overview: OverviewResponse | null
  openAlertCount?: number
  onRefreshOverview?: () => void
  /** Current filtered supplier IDs — used after "Refresh data" to scope AUTO alerts. */
  onAlertScanScopeChange?: (supplierIds: string[]) => void
  refreshing?: boolean
  refreshedAtLabel?: string
  refreshScopeHint?: string
  alertsRefreshKey?: number
}) {
  const [selCountry, setSelCountry] = useState('')
  const [selMaterialClass, setSelMaterialClass] = useState('')
  const [selMaterialCode, setSelMaterialCode] = useState('')
  const [selSupplier, setSelSupplier] = useState('')
  const [cascadeOpts, setCascadeOpts] = useState<CascadeResponse | null>(null)
  const [methodology, setMethodology] = useState<Record<string, unknown> | null>(null)
  const [materialLabels, setMaterialLabels] = useState<Record<string, string>>({})
  const [portfolioAlerts, setPortfolioAlerts] = useState<AlertRecord[]>([])
  const location = useLocation()

  useEffect(() => {
    let cancel = false
    axios
      .get<{ alerts: AlertRecord[] }>(
        '/api/alerts?status=open&limit=10000&include_priority=1&severity=critical',
      )
      .then((r) => {
        if (!cancel) setPortfolioAlerts(r.data.alerts ?? [])
      })
      .catch(() => {
        if (!cancel) setPortfolioAlerts([])
      })
    return () => {
      cancel = true
    }
  }, [alertsRefreshKey])

  useEffect(() => {
    const h = (location.hash || '').replace(/^#/, '')
    if (h === 'critical-alerts') {
      requestAnimationFrame(() => {
        document.getElementById('critical-alerts')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      })
    }
  }, [location.hash, alertsRefreshKey])

  useEffect(() => {
    axios
      .get<{
        materials?: {
          material_code: string
          material_class: string
          material_subclass: string
          material_key?: string
        }[]
      }>('/api/filters')
      .then((r) => {
        const m: Record<string, string> = {}
        for (const x of r.data.materials ?? []) {
          const code = String(x.material_code ?? '').trim()
          if (!code) continue
          const name = String(x.material_key ?? '').trim()
          const cls = String(x.material_class ?? '').trim()
          const sub = String(x.material_subclass ?? '').trim()
          const title = name || code
          m[code] = [title, cls && `${cls}`, sub && `${sub}`, `(${code})`].filter(Boolean).join(' · ')
        }
        setMaterialLabels(m)
      })
      .catch(() => setMaterialLabels({}))
  }, [])

  useEffect(() => {
    const body: Record<string, string> = {}
    if (selSupplier) body.supplier_id = selSupplier
    if (selCountry) body.country = selCountry
    if (selMaterialCode) body.material_code = selMaterialCode
    if (selMaterialClass) body.material_class = selMaterialClass
    axios.post<CascadeResponse>('/api/filters/cascade', body).then((r) => setCascadeOpts(r.data)).catch(() => {})
  }, [selSupplier, selCountry, selMaterialCode, selMaterialClass])

  /** Drop selections that are no longer valid after cascade options refresh (AND logic). */
  useEffect(() => {
    if (!cascadeOpts) return
    const supIds = new Set((cascadeOpts.suppliers ?? []).map((s) => s.supplier_id))
    const countries = new Set(cascadeOpts.countries ?? [])
    const codes = new Set(cascadeOpts.material_codes ?? [])
    const classes = new Set(cascadeOpts.material_classes ?? [])

    startTransition(() => {
      if (selSupplier && (supIds.size === 0 || !supIds.has(selSupplier))) setSelSupplier('')
      if (selCountry && (countries.size === 0 || !countries.has(selCountry))) setSelCountry('')
      if (selMaterialCode && (codes.size === 0 || !codes.has(selMaterialCode))) setSelMaterialCode('')
      if (selMaterialClass && (classes.size === 0 || !classes.has(selMaterialClass))) setSelMaterialClass('')
    })
  }, [cascadeOpts, selSupplier, selCountry, selMaterialCode, selMaterialClass])

  useEffect(() => {
    axios.get<Record<string, unknown>>('/api/methodology').then((r) => setMethodology(r.data)).catch(() => {})
  }, [])

  const suppliers = cascadeOpts?.suppliers ?? overview?.suppliers?.map((s) => ({
    supplier_id: s.supplier_id,
    supplier_name: s.supplier_name,
    country: s.country,
  })) ?? []
  const countriesOpts = cascadeOpts?.countries ?? overview?.summary?.countries ?? []
  const classOpts = cascadeOpts?.material_classes?.length
    ? cascadeOpts.material_classes
    : (overview?.summary?.material_classes ?? [])
  const materialCodeOpts = cascadeOpts?.material_codes ?? []

  const filtered = useMemo(() => {
    let rows: SupplierRow[] = overview?.suppliers ?? []
    if (selSupplier) rows = rows.filter((r) => strEq(r.supplier_id, selSupplier))
    if (selCountry) rows = rows.filter((r) => r.country === selCountry)
    if (selMaterialClass) rows = rows.filter((r) => (r.material_classes ?? []).includes(selMaterialClass))
    if (selMaterialCode) rows = rows.filter((r) => (r.material_codes ?? []).includes(selMaterialCode))
    return rows
  }, [overview, selSupplier, selCountry, selMaterialClass, selMaterialCode])

  const rowById = useMemo(() => {
    const m = new Map<string, SupplierRow>()
    for (const r of overview?.suppliers ?? []) m.set(r.supplier_id, r)
    return m
  }, [overview])

  const supplierRowsByIdFiltered = useMemo(() => {
    const m = new Map<string, SupplierRow>()
    for (const r of filtered) m.set(r.supplier_id, r)
    return m
  }, [filtered])

  /** Only set when a supplier is explicitly chosen — avoids implying a single "selected" supplier when showing the full portfolio. */
  const pillarFocalSupplierId = selSupplier.trim() ? selSupplier : null

  const portfolioIds = useMemo(() => filtered.map((r) => r.supplier_id), [filtered])

  useEffect(() => {
    onAlertScanScopeChange?.(portfolioIds)
  }, [portfolioIds, onAlertScanScopeChange])

  const clearFilters = () => {
    setSelCountry('')
    setSelMaterialClass('')
    setSelMaterialCode('')
    setSelSupplier('')
  }

  const filterActive = Boolean(selCountry || selMaterialClass || selMaterialCode || selSupplier)

  return (
    <div className="min-h-full bg-[#e8ecf3] text-slate-900">
      <div className="mx-auto max-w-[1800px] px-3 py-4 ps-[max(0.75rem,env(safe-area-inset-left))] pe-[max(0.75rem,env(safe-area-inset-right))] pb-[max(1.25rem,env(safe-area-inset-bottom))] sm:px-5 sm:py-6 lg:px-8">
        {/* Reference: single white command bar — title, status, filters */}
        <div className="mb-6 rounded-2xl border border-slate-200/90 bg-white shadow-[0_4px_24px_rgba(15,23,42,0.06)]">
          <div className="border-b border-slate-100 px-4 py-5 sm:px-8 sm:py-6">
            <div className="flex flex-col gap-5 xl:flex-row xl:items-start xl:justify-between">
              <div className="min-w-0">
                <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-[1.65rem]">
                  Supplier Risk Intelligence
                </h1>
                <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-slate-500">
                  AI-Powered Risk Assessment &amp; Alternative Recommendations.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-4 xl:shrink-0">
                <div className="flex items-center gap-2 text-sm">
                  <span className="relative flex h-2.5 w-2.5">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400/50 opacity-40" />
                    <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-emerald-500" />
                  </span>
                  <span className="font-medium text-slate-600">Risk model status:</span>
                  <span className="font-bold text-emerald-600">Active</span>
                </div>
                <div className="hidden h-8 w-px bg-slate-200 sm:block" aria-hidden />
                <div className="min-w-0 text-right sm:text-left">
                  <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Last updated</p>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">{refreshedAtLabel}</p>
                </div>
              </div>
            </div>

            <div className="mt-6 flex min-w-0 flex-nowrap items-end gap-x-2 gap-y-3 overflow-x-auto pb-1 [-ms-overflow-style:none] [scrollbar-width:thin] [&::-webkit-scrollbar]:h-1.5">
              <FilterSelect
                label="Country / region"
                value={selCountry}
                onChange={(v) => setSelCountry(v)}
                options={countriesOpts.map((c) => ({ v: c, l: c }))}
                placeholder="All countries"
                compact
              />
              <FilterSelect
                label="Material class"
                value={selMaterialClass}
                onChange={(v) => setSelMaterialClass(v)}
                options={classOpts.map((c) => ({ v: c, l: c }))}
                placeholder="All classes"
                wide
                compact
              />
              <FilterSelect
                label="Material (name & code)"
                value={selMaterialCode}
                onChange={(v) => setSelMaterialCode(v)}
                options={materialCodeOpts.map((c) => ({
                  v: c,
                  l: materialLabels[c] || c,
                }))}
                placeholder="All materials"
                wide
                compact
              />
              <FilterSelect
                label="Supplier / vendor"
                value={selSupplier}
                onChange={(v) => setSelSupplier(v)}
                options={suppliers.map((s) => ({
                  v: s.supplier_id,
                  l: `${s.supplier_id} — ${s.supplier_name ?? ''} (${s.country ?? '?'})`.trim(),
                }))}
                placeholder="All suppliers"
                wide
                compact
              />
              <div className="flex shrink-0 items-end gap-2">
                <button
                  type="button"
                  title={refreshScopeHint}
                  disabled={refreshing || !onRefreshOverview}
                  onClick={() => onRefreshOverview?.()}
                  className="h-11 whitespace-nowrap rounded-xl bg-slate-900 px-4 text-sm font-semibold text-white shadow-sm hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50 sm:px-5"
                >
                  {refreshing ? 'Refreshing…' : 'Refresh data'}
                </button>
                {filterActive ? (
                  <button
                    type="button"
                    onClick={clearFilters}
                    className="h-11 whitespace-nowrap rounded-xl border border-slate-200 bg-white px-3 text-sm font-semibold text-blue-600 hover:bg-slate-50 sm:px-4"
                  >
                    Clear filters
                  </button>
                ) : null}
              </div>
            </div>

          </div>
        </div>

        <TopStatsBar filtered={filtered} openAlertCount={openAlertCount} alertsRefreshKey={alertsRefreshKey} />

        <section className="mb-6">
          <RiskDimensionSummaryCards
            rows={filtered}
            focalSupplierId={pillarFocalSupplierId}
            trendRefreshKey={alertsRefreshKey}
          />
        </section>

        <section className="mb-8">
          <OverviewRiskColumns
            filtered={filtered}
            methodology={methodology}
            focalSupplierId={pillarFocalSupplierId}
            rowById={rowById}
            trendRefreshKey={alertsRefreshKey}
          />
        </section>

        <div className="mb-8 grid grid-cols-1 gap-4 lg:grid-cols-2 lg:items-start">
          <AlertsRail
            refreshKey={alertsRefreshKey}
            openCount={openAlertCount}
            supplierRowsById={supplierRowsByIdFiltered}
            onlyForOverallCriticalSuppliers
            riskDataAsOfIso={overview?.meta?.overview_generated_at}
          />
          <CriticalAlternatesPanel
            filteredRows={filtered}
            rowById={rowById}
            refreshKey={alertsRefreshKey}
            openAlertsForPortfolio={portfolioAlerts}
          />
        </div>

      </div>
    </div>
  )
}

function TopStatsBar({
  filtered,
  openAlertCount,
  alertsRefreshKey = 0,
}: {
  filtered: SupplierRow[]
  openAlertCount: number
  alertsRefreshKey?: number
}) {
  const [scopedAlertCount, setScopedAlertCount] = useState<number | null>(null)
  const [alertsCountLoading, setAlertsCountLoading] = useState(true)

  useEffect(() => {
    let cancel = false
    const ids = new Set(
      filtered.map((r) => String(r.supplier_id || '').trim()).filter(Boolean),
    )
    if (ids.size === 0) {
      setScopedAlertCount(0)
      setAlertsCountLoading(false)
      return () => {
        cancel = true
      }
    }
    setAlertsCountLoading(true)
    axios
      .get<{ alerts: { supplier_id?: string }[] }>(
        '/api/alerts?status=open&severity=critical&limit=10000',
      )
      .then((r) => {
        if (cancel) return
        const list = r.data.alerts ?? []
        const criticalIds = new Set(
          filtered
            .filter((row) => String(row.overall_risk_level || '').trim().toUpperCase() === 'CRITICAL')
            .map((row) => String(row.supplier_id || '').trim())
            .filter(Boolean),
        )
        const n = list.filter((a) => {
          const sid = String(a.supplier_id || '').trim()
          return criticalIds.has(sid)
        }).length
        setScopedAlertCount(n)
      })
      .catch(() => {
        if (!cancel) setScopedAlertCount(null)
      })
      .finally(() => {
        if (!cancel) setAlertsCountLoading(false)
      })
    return () => {
      cancel = true
    }
  }, [filtered, alertsRefreshKey])

  const avg = avgScore(filtered, 'overall_risk_score')
  const dist = levelDistribution(filtered, 'overall_risk_level')
  const highRiskPct = filtered.length > 0
    ? (((dist.HIGH + dist.CRITICAL) / filtered.length) * 100).toFixed(1)
    : '0'

  const alertValue = alertsCountLoading
    ? '…'
    : String(scopedAlertCount ?? openAlertCount)
  const alertSub = alertsCountLoading
    ? undefined
    : scopedAlertCount !== null && openAlertCount > scopedAlertCount
      ? `${openAlertCount} open portfolio-wide`
      : 'Open critical alerts · suppliers in current filters'

  return (
    <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
      <StatCard
        label="Suppliers Monitored"
        value={filtered.length.toLocaleString()}
        icon="📊"
        accent="bg-blue-50 text-blue-700 border-blue-200"
      />
      <StatCard
        label="High Risk Suppliers"
        value={`${highRiskPct}%`}
        icon="⚠"
        accent="bg-amber-50 text-amber-800 border-amber-200"
        sub={`${dist.HIGH + dist.CRITICAL} of ${filtered.length}`}
      />
      <StatCard
        label="Critical Alerts"
        value={alertValue}
        icon="🔔"
        accent="bg-rose-50 text-rose-700 border-rose-200"
        sub={alertSub}
      />
      <StatCard
        label="Avg. Risk Score"
        value={avg != null ? avg.toFixed(1) : '—'}
        icon="📈"
        accent="bg-slate-50 text-slate-700 border-slate-200"
        sub="/100"
      />
    </div>
  )
}

function StatCard({
  label,
  value,
  icon,
  accent,
  sub,
}: {
  label: string
  value: string
  icon: string
  accent: string
  sub?: string
}) {
  return (
    <div className={`rounded-2xl border px-4 py-4 shadow-sm ${accent}`}>
      <div className="flex items-center gap-2">
        <span className="text-lg">{icon}</span>
        <p className="text-[10px] font-bold uppercase tracking-wider opacity-70">{label}</p>
      </div>
      <p className="mt-2 text-2xl font-bold tabular-nums">
        {value}
        {sub ? <span className="ml-1 text-sm font-medium opacity-60">{sub}</span> : null}
      </p>
    </div>
  )
}

function FilterSelect({
  label,
  value,
  onChange,
  options,
  placeholder,
  wide,
  compact,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  options: { v: string; l: string }[]
  placeholder: string
  wide?: boolean
  /** Tighter min-widths so filters + actions fit one row on xl screens. */
  compact?: boolean
}) {
  const widthCls = compact
    ? wide
      ? 'min-w-[140px] flex-1 sm:min-w-[160px] sm:max-w-[220px] xl:max-w-none xl:flex-1'
      : 'min-w-[120px] flex-1 sm:min-w-[140px] sm:max-w-[180px] xl:max-w-none xl:flex-1'
    : wide
      ? 'min-w-[200px] sm:min-w-[220px]'
      : 'min-w-[160px] sm:min-w-[180px]'
  return (
    <label className={`flex shrink-0 flex-col gap-1.5 ${widthCls}`}>
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-11 rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-800 shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500/25"
      >
        <option value="">{placeholder}</option>
        {options.map((o) => (
          <option key={o.v} value={o.v}>
            {o.l}
          </option>
        ))}
      </select>
    </label>
  )
}
