import { useState, useEffect, useCallback, useRef, startTransition } from 'react'
import { Routes, Route, useLocation, Navigate, useNavigate } from 'react-router-dom'
import axios from 'axios'
import AppSidebar from './components/AppSidebar'
import AssistantDock from './components/AssistantDock'
import LandingTab from './tabs/LandingTab'
import AnalysisTab from './tabs/AnalysisTab'
import type { OverviewResponse } from './types/overview'
import type { AlertRecord } from './types/api'

function formatRefreshedAt(iso: string | undefined): string {
  if (!iso) return '—'
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return '—'
    return d.toLocaleString(undefined, {
      dateStyle: 'medium',
      timeStyle: 'medium',
    })
  } catch {
    return '—'
  }
}

function OpenAssistantRoute({ onOpen }: { onOpen: () => void }) {
  const navigate = useNavigate()
  useEffect(() => {
    onOpen()
    navigate('/', { replace: true })
  }, [navigate, onOpen])
  return (
    <div className="flex min-h-[40vh] items-center justify-center text-sm text-slate-500">Opening assistant…</div>
  )
}

export default function App() {
  const location = useLocation()
  const [overview, setOverview] = useState<OverviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [openAlertCount, setOpenAlertCount] = useState(0)
  const [alertsRailKey, setAlertsRailKey] = useState(0)
  const [navOpen, setNavOpen] = useState(false)
  const [assistantOpen, setAssistantOpen] = useState(false)
  const openAssistant = useCallback(() => setAssistantOpen(true), [])
  /** Supplier IDs matching landing-page filters; auto-scan after refresh uses this scope. */
  const alertScanScopeIdsRef = useRef<string[] | null>(null)
  const setAlertScanScope = useCallback((ids: string[]) => {
    alertScanScopeIdsRef.current = ids
  }, [])

  const loadOverview = useCallback((refresh = false, opts?: { supplierIds?: string[]; quick?: boolean }) => {
    const qs = new URLSearchParams()
    if (refresh) qs.set('refresh', '1')
    if (opts?.supplierIds && opts.supplierIds.length > 0) qs.set('supplier_ids', opts.supplierIds.join(','))
    /** First paint: skip live yfinance/weather/news per supplier — can take many minutes for large portfolios. */
    if (!refresh && opts?.quick) qs.set('live_fin_geo', 'false')
    const q = qs.toString()
    const url = q ? `/api/overview?${q}` : '/api/overview'
    return axios.get<OverviewResponse>(url).then((r) => {
      setOverview(r.data)
      return r.data
    })
  }, [])

  const refreshOpenAlerts = useCallback(() => {
    axios
      .get<{ alerts: AlertRecord[] }>('/api/alerts?status=open&severity=critical&limit=10000')
      .then((r) => setOpenAlertCount(r.data.alerts?.length ?? 0))
      .catch(() => setOpenAlertCount(0))
  }, [])

  useEffect(() => {
    loadOverview(false, { quick: true })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [loadOverview])

  useEffect(() => {
    refreshOpenAlerts()
  }, [refreshOpenAlerts, overview])

  useEffect(() => {
    startTransition(() => {
      setNavOpen(false)
    })
  }, [location.pathname])

  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1024px)')
    const onChange = () => {
      if (mq.matches) setNavOpen(false)
    }
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  useEffect(() => {
    if (navOpen) {
      const prev = document.body.style.overflow
      document.body.style.overflow = 'hidden'
      return () => {
        document.body.style.overflow = prev
      }
    }
    return undefined
  }, [navOpen])

  /** Batch-only rebuild (no live fin/geo for every supplier). Use landing “Refresh data” for live pillar pulls. */
  const reloadOverview = useCallback(() => loadOverview(true), [loadOverview])

  const handleFetchLiveRefresh = useCallback(() => {
    if (refreshing) return
    setRefreshing(true)
    const scope = alertScanScopeIdsRef.current
    const payload =
      location.pathname === '/' && scope && scope.length > 0 ? { supplier_ids: scope } : {}
    const p =
      scope && scope.length === 0
        ? loadOverview(true)
        : loadOverview(true, scope && scope.length > 0 ? { supplierIds: scope } : undefined)
    p.then(() => axios.post('/api/alerts/auto-scan', payload))
      .catch(() => {})
      .finally(() => {
        setRefreshing(false)
        refreshOpenAlerts()
        setAlertsRailKey((k) => k + 1)
      })
  }, [loadOverview, refreshing, refreshOpenAlerts, location.pathname])

  if (loading) {
    return (
      <div className="min-h-screen bg-[#0a1a3a] flex items-center justify-center">
        <div className="text-center">
          <div className="w-14 h-14 border-4 border-blue-400 border-t-transparent rounded-full animate-spin mx-auto mb-4" />
          <p className="text-blue-200 text-lg font-medium">Loading Supply Risk Data...</p>
          <p className="text-blue-300/50 text-sm mt-1">Initializing risk engine</p>
        </div>
      </div>
    )
  }

  const refreshedIso = overview?.meta?.overview_generated_at
  const refreshHint = overview?.meta?.refresh_scope
  const meta = overview?.meta
  const liveFreshnessLine =
    meta &&
    (meta.live_fin_geo_applied ?? 0) > 0 &&
    meta.live_fetch_workers != null
      ? `Live fin/geo: ${meta.live_fin_geo_applied} suppliers · ${meta.live_geo_country_fetches ?? 0} country pulls · ${meta.live_fetch_workers} parallel workers`
      : null
  const showGlobalHeader = location.pathname !== '/'

  return (
    <div className="relative flex min-h-[100dvh] min-h-screen bg-[#e8ecf3] text-gray-900">
      {navOpen ? (
        <button
          type="button"
          className="fixed inset-0 z-30 bg-slate-950/55 backdrop-blur-[1px] lg:hidden"
          aria-label="Close navigation menu"
          onClick={() => setNavOpen(false)}
        />
      ) : null}
      <AppSidebar
        openAlertCount={openAlertCount}
        mobileOpen={navOpen}
        onClose={() => setNavOpen(false)}
        onOpenAssistant={() => {
          setAssistantOpen(true)
          setNavOpen(false)
        }}
      />
      <div className="flex min-h-[100dvh] min-h-screen min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-slate-900/80 bg-[#0b1220] py-2.5 text-white shadow-sm lg:hidden ps-[max(0.75rem,env(safe-area-inset-left))] pe-[max(0.75rem,env(safe-area-inset-right))] pt-[max(0.35rem,env(safe-area-inset-top))]">
          <button
            type="button"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl text-white hover:bg-white/10"
            aria-expanded={navOpen}
            aria-controls="app-sidebar-nav"
            aria-label="Open navigation menu"
            onClick={() => setNavOpen(true)}
          >
            <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} aria-hidden>
              <path strokeLinecap="round" d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-bold tracking-tight">INSIGHTAI</p>
            <p className="truncate text-[10px] text-slate-400">Supply risk</p>
          </div>
          {openAlertCount > 0 ? (
            <span className="shrink-0 rounded-full bg-amber-400 px-2 py-0.5 text-xs font-bold text-slate-900">
              {openAlertCount > 99 ? '99+' : openAlertCount}
            </span>
          ) : null}
        </header>
        {showGlobalHeader ? (
          <header className="bg-[#0a1a3a] text-white shrink-0">
            <div className="px-6 py-2.5 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between border-b border-blue-900/50">
              <div className="flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={handleFetchLiveRefresh}
                  disabled={refreshing}
                  title={refreshHint}
                  className="px-4 py-2 rounded-lg text-sm font-semibold bg-blue-500 hover:bg-blue-400 disabled:opacity-60 disabled:cursor-not-allowed text-white shadow-sm shrink-0"
                >
                  {refreshing ? 'Refreshing…' : 'Refresh data'}
                </button>
                <div className="text-xs text-blue-200/90 leading-snug min-w-0">
                  <div className="font-medium text-blue-100">Last updated</div>
                  <div className="tabular-nums text-blue-200">{formatRefreshedAt(refreshedIso)}</div>
                  {liveFreshnessLine ? (
                    <div className="mt-1 text-[10px] text-emerald-200/90 max-w-[min(100%,22rem)]" title={refreshHint}>
                      {liveFreshnessLine}
                    </div>
                  ) : null}
                </div>
              </div>
              <p className="text-[10px] text-blue-300/80 max-w-xl leading-relaxed sm:text-right">
                First open uses batch scores (fast). Refresh data runs parallel live pulls — financial per supplier in
                scope, geopolitical once per country — for your current filters (or the full list when none selected).
              </p>
            </div>
            <div className="px-6 flex items-center justify-between h-12">
              <div>
                <h1 className="text-base font-bold tracking-tight leading-tight">NTT DATA</h1>
                <p className="text-[10px] text-blue-300 tracking-widest uppercase">Supply Risk Management</p>
              </div>
            </div>
          </header>
        ) : null}

        <main className="flex-1 overflow-auto pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <Routes>
            <Route
              path="/"
              element={
                <LandingTab
                  overview={overview}
                  openAlertCount={openAlertCount}
                  onRefreshOverview={handleFetchLiveRefresh}
                  onAlertScanScopeChange={setAlertScanScope}
                  refreshing={refreshing}
                  refreshedAtLabel={formatRefreshedAt(refreshedIso)}
                  refreshScopeHint={refreshHint}
                  alertsRefreshKey={alertsRailKey}
                />
              }
            />
            <Route path="/analysis" element={<AnalysisTab overview={overview} onReloadOverview={reloadOverview} />} />
            <Route path="/chat" element={<OpenAssistantRoute onOpen={openAssistant} />} />
            <Route path="/alerts" element={<Navigate to={{ pathname: '/', hash: 'critical-alerts' }} replace />} />
            <Route path="/alternates" element={<Navigate to="/" replace />} />
            <Route path="/suppliers" element={<Navigate to="/" replace />} />
            <Route path="/ai" element={<OpenAssistantRoute onOpen={openAssistant} />} />
          </Routes>
        </main>
      </div>
      {!assistantOpen ? (
        <button
          type="button"
          onClick={() => setAssistantOpen(true)}
          className="fixed bottom-5 right-5 z-[55] flex h-14 w-14 items-center justify-center rounded-full border border-slate-700 bg-slate-900 text-2xl shadow-lg transition-transform hover:scale-105 hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-400/50 sm:bottom-6 sm:right-6"
          aria-label="Open assistant"
          title="Assistant"
        >
          <span aria-hidden>💬</span>
        </button>
      ) : null}
      <AssistantDock open={assistantOpen} onClose={() => setAssistantOpen(false)} />
    </div>
  )
}
