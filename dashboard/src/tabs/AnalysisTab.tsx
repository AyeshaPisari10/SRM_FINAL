import { useState, useMemo, useEffect, useCallback } from 'react'
import { useSearchParams } from 'react-router-dom'
import axios from 'axios'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import RiskBarChart from '../components/RiskBarChart'
import KpiPanel from '../components/KpiPanel'
import MethodologyPanel from '../components/MethodologyPanel'
import OverallWeightsPanel from '../components/OverallWeightsPanel'
import type {
  CascadeResponse,
  KpiComponentRow,
  LiveRiskResult,
  OverviewResponse,
  RiskDist,
  SupplierRow,
} from '../types/overview'

type RiskTypeId = 'overall' | 'performance' | 'financial' | 'geopolitical' | 'dependency'

const RISK_TYPES: { id: RiskTypeId; label: string; color: string }[] = [
  { id: 'overall', label: 'Overall risk', color: '#0f172a' },
  { id: 'performance', label: 'Operational risk', color: '#2563eb' },
  { id: 'financial', label: 'Financial risk', color: '#7c3aed' },
  { id: 'geopolitical', label: 'Geopolitical risk', color: '#d97706' },
  { id: 'dependency', label: 'Dependency risk', color: '#dc2626' },
]

const LEVEL_FIELD: Record<RiskTypeId, keyof SupplierRow> = {
  overall: 'overall_risk_level',
  performance: 'performance_risk_level',
  financial: 'financial_risk_level',
  geopolitical: 'geopolitical_risk_level',
  dependency: 'dependency_risk_level',
}

const METH_KEY: Record<RiskTypeId, string> = {
  overall: 'overall',
  performance: 'performance',
  financial: 'financial',
  geopolitical: 'geopolitical',
  dependency: 'dependency',
}

const SORT_SCORE_FIELD: Record<RiskTypeId, keyof SupplierRow> = {
  overall: 'overall_risk_score',
  performance: 'performance_risk_score',
  financial: 'financial_risk_score',
  geopolitical: 'geopolitical_risk_score',
  dependency: 'dependency_risk_score',
}

function normalizeLevel(raw: unknown): string {
  if (raw == null || raw === '') return ''
  const s = String(raw).trim().toUpperCase()
  if (['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].includes(s)) return s
  return ''
}

function numOrNull(v: unknown): number | null {
  if (v == null || Number.isNaN(Number(v))) return null
  return parseFloat(Number(v).toFixed(1))
}

/* kpiHelpText removed — verbose descriptions cleared from UI */

export default function AnalysisTab({
  overview,
  onReloadOverview,
}: {
  overview: OverviewResponse | null
  onReloadOverview?: () => Promise<unknown>
}) {
  const [searchParams] = useSearchParams()
  const [riskType, setRiskType] = useState<RiskTypeId>('performance')
  const [selSupplier, setSelSupplier] = useState('')
  const [selCountry, setSelCountry] = useState('')
  const [selMaterialClass, setSelMaterialClass] = useState('')
  const [selMaterialSubclass, setSelMaterialSubclass] = useState('')
  const [cascadeOpts, setCascadeOpts] = useState<CascadeResponse | null>(null)
  const [liveResult, setLiveResult] = useState<LiveRiskResult | null>(null)
  const [liveFetching, setLiveFetching] = useState(false)
  const [methodology, setMethodology] = useState<Record<string, unknown> | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [levelFilter, setLevelFilter] = useState<string>('')

  useEffect(() => {
    const p = (searchParams.get('pillar') || searchParams.get('risk') || '').toLowerCase()
    const map: Record<string, RiskTypeId> = {
      geopolitical: 'geopolitical',
      geo: 'geopolitical',
      operational: 'performance',
      performance: 'performance',
      dependency: 'dependency',
      financial: 'financial',
      overall: 'overall',
    }
    if (p && map[p]) queueMicrotask(() => setRiskType(map[p]))
  }, [searchParams])

  useEffect(() => {
    const sid = (searchParams.get('supplier_id') || searchParams.get('supplier') || '').trim()
    if (sid) queueMicrotask(() => setSelSupplier(sid))
  }, [searchParams])

  useEffect(() => {
    axios.get<Record<string, unknown>>('/api/methodology').then((r) => setMethodology(r.data)).catch(() => {})
  }, [])

  useEffect(() => {
    const body: Record<string, string> = {}
    if (selSupplier) body.supplier_id = selSupplier
    if (selCountry) body.country = selCountry
    if (selMaterialClass) body.material_class = selMaterialClass
    if (selMaterialSubclass) body.material_subclass = selMaterialSubclass
    axios.post<CascadeResponse>('/api/filters/cascade', body).then((r) => setCascadeOpts(r.data)).catch(() => {})
  }, [selSupplier, selCountry, selMaterialClass, selMaterialSubclass])

  const handleSync = useCallback(() => {
    if (!onReloadOverview || syncing) return
    setSyncing(true)
    Promise.resolve(onReloadOverview())
      .catch(() => {})
      .finally(() => setSyncing(false))
  }, [onReloadOverview, syncing])

  const suppliers = cascadeOpts?.suppliers ?? overview?.suppliers?.map((s) => ({
    supplier_id: s.supplier_id, supplier_name: s.supplier_name, country: s.country,
  })) ?? []
  const countriesOpts = cascadeOpts?.countries ?? overview?.summary?.countries ?? []
  const classOpts = cascadeOpts?.material_classes?.length
    ? cascadeOpts.material_classes
    : (overview?.summary?.material_classes ?? [])
  const subclassOpts = cascadeOpts?.material_subclasses ?? []

  const filteredRows = useMemo(() => {
    let rows = overview?.suppliers ?? []
    if (selSupplier) rows = rows.filter((r) => strEq(r.supplier_id, selSupplier))
    if (selCountry) rows = rows.filter((r) => r.country === selCountry)
    if (selMaterialClass) rows = rows.filter((r) => r.material_classes?.includes(selMaterialClass))
    if (selMaterialSubclass) rows = rows.filter((r) => r.material_subclasses?.includes(selMaterialSubclass))
    return rows
  }, [overview, selSupplier, selCountry, selMaterialClass, selMaterialSubclass])

  const levelField = LEVEL_FIELD[riskType]

  const pillarElevatedRows = useMemo(() => {
    return filteredRows.filter((r) => {
      const lv = normalizeLevel(r[levelField])
      return lv === 'HIGH' || lv === 'CRITICAL'
    })
  }, [filteredRows, levelField])

  const distribution = useMemo(() => {
    const dist: RiskDist = { LOW: 0, MEDIUM: 0, HIGH: 0, CRITICAL: 0 }
    for (const r of filteredRows) {
      const lv = normalizeLevel(r[levelField])
      if (lv === 'LOW' || lv === 'MEDIUM' || lv === 'HIGH' || lv === 'CRITICAL') dist[lv]++
    }
    return dist
  }, [filteredRows, levelField])

  const kpiComponents = useMemo((): KpiComponentRow[] | null => {
    if (riskType === 'performance') {
      return extractAgg(filteredRows, 'perf_components', [
        { key: 'delivery_risk', label: 'Delivery risk' },
        { key: 'quality_risk', label: 'Quality risk' },
        { key: 'fill_rate_risk', label: 'Fill rate risk' },
        { key: 'rejection_risk', label: 'Rejection risk' },
      ])
    }
    if (riskType === 'dependency') {
      return extractAgg(filteredRows, 'dep_components', [
        { key: 'spend_concentration_risk', label: 'Spend concentration' },
        { key: 'material_single_source_risk', label: 'Single source' },
        { key: 'geographic_concentration_risk', label: 'Geo concentration' },
        { key: 'spend_volatility_risk', label: 'Spend volatility' },
        { key: 'lead_time_risk', label: 'Lead time' },
      ])
    }
    if (riskType === 'overall') {
      return [
        { key: 'op', label: 'Operational (avg)', value: numOrNull(avgNum(filteredRows, 'performance_risk_score')) },
        { key: 'fin', label: 'Financial (avg)', value: numOrNull(avgNum(filteredRows, 'financial_risk_score')) },
        { key: 'geo', label: 'Geopolitical (avg)', value: numOrNull(avgNum(filteredRows, 'geopolitical_risk_score')) },
        { key: 'dep', label: 'Dependency (avg)', value: numOrNull(avgNum(filteredRows, 'dependency_risk_score')) },
      ]
    }
    if (riskType === 'financial') {
      return extractAgg(filteredRows, 'fin_components', [
        { key: 'debt_risk', label: 'Debt risk' },
        { key: 'liquidity_risk', label: 'Liquidity risk' },
        { key: 'profitability_risk', label: 'Profitability risk' },
        { key: 'volatility_risk', label: 'Volatility risk' },
        { key: 'market_trend_risk', label: 'Market trend risk' },
        { key: 'news_sentiment_risk', label: 'News sentiment risk' },
      ])
    }
    if (riskType === 'geopolitical') {
      return extractAgg(filteredRows, 'geo_components', [
        { key: 'weather_severity_risk', label: 'Weather severity' },
        { key: 'earthquake_risk', label: 'Earthquake risk' },
        { key: 'disaster_alert_risk', label: 'Disaster alert risk' },
        { key: 'news_sentiment_risk', label: 'War & conflict (news)' },
      ])
    }
    return null
  }, [filteredRows, riskType])

  const fetchLive = () => {
    if (riskType === 'overall' || riskType === 'financial') {
      if (!selSupplier) return
    }
    if (riskType === 'geopolitical' && !selSupplier && !selCountry) return

    setLiveFetching(true)
    setLiveResult(null)
    const body: Record<string, string> = { risk_type: riskType === 'overall' ? 'overall' : riskType }
    if (selSupplier) body.supplier_id = selSupplier
    if (selCountry) body.country = selCountry
    axios.post<LiveRiskResult>('/api/risk', body)
      .then((r) => { setLiveResult(r.data); setLiveFetching(false) })
      .catch((e: { response?: { data?: { error?: string } } }) => {
        setLiveResult({ error: e.response?.data?.error ?? 'Failed' })
        setLiveFetching(false)
      })
  }

  const liveComponents = useMemo((): Record<string, number | undefined> | null => {
    if (!liveResult || liveResult.error) return null
    if (riskType === 'overall') {
      return {
        Performance: liveResult.performance?.performance_risk_score,
        Financial: liveResult.financial?.financial_risk_score,
        Geopolitical: liveResult.geopolitical?.geopolitical_risk_score,
        Dependency: liveResult.dependency?.dependency_risk_score,
      }
    }
    const raw = liveResult.components ?? liveResult.financial_components
    if (!raw) return null
    const out: Record<string, number | undefined> = {}
    for (const [k, v] of Object.entries(raw)) {
      if (typeof v === 'number' && !Number.isNaN(v)) out[k] = v
      else if (v != null && !Number.isNaN(Number(v))) out[k] = Number(v)
    }
    return out
  }, [liveResult, riskType])

  const showFetchBtn = riskType === 'financial' || riskType === 'geopolitical' || riskType === 'overall'
  const fetchDisabled = liveFetching || (
    riskType === 'geopolitical' ? (!selSupplier && !selCountry) : !selSupplier
  )

  const totalInDist = Object.values(distribution).reduce((a, b) => a + b, 0)
  const chartDistribution = totalInDist > 0 ? distribution : null

  const dominantLevel = chartDistribution
    ? topLevel(chartDistribution)
    : (typeof liveResult?.overall_risk_level === 'string' ? liveResult.overall_risk_level
      : typeof liveResult?.risk_level === 'string' ? liveResult.risk_level : '—')

  const activeRiskMeta = RISK_TYPES.find((r) => r.id === riskType) ?? RISK_TYPES[0]

  return (
    <div className="max-w-[1400px] mx-auto px-6 py-8 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="h-10 w-1.5 rounded-full" style={{ backgroundColor: activeRiskMeta.color }} />
          <div>
            <h1 className="text-xl font-bold text-slate-900">{activeRiskMeta.label}</h1>
          </div>
        </div>
        {onReloadOverview && (
          <button
            type="button"
            onClick={handleSync}
            disabled={syncing}
            className="text-xs font-semibold px-4 py-2 rounded-lg bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-50 shrink-0"
          >
            {syncing ? 'Syncing…' : 'Sync batch scores'}
          </button>
        )}
      </div>

      {riskType === 'overall' && (
        <OverallWeightsPanel methodologyOverall={methodology?.overall as { components?: Array<{ id?: string; weight?: number; label?: string }> } | undefined} />
      )}

      <div className="flex items-center gap-3 flex-wrap bg-white border border-gray-200 rounded-xl p-3 shadow-sm">
        <Select
          value={selCountry}
          onChange={(v) => { setSelCountry(v); setSelSupplier(''); setLiveResult(null) }}
          placeholder="All countries"
          options={countriesOpts.map((c) => ({ v: c, l: c }))}
        />
        <Select
          value={selSupplier}
          onChange={(v) => { setSelSupplier(v); setLiveResult(null) }}
          placeholder="All suppliers"
          options={suppliers.map((s) => ({ v: s.supplier_id, l: `${s.supplier_id} — ${s.supplier_name ?? ''}` }))}
          wide
        />
        <Select
          value={selMaterialClass}
          onChange={(v) => { setSelMaterialClass(v); setSelMaterialSubclass(''); setLiveResult(null) }}
          placeholder="All material classes"
          options={classOpts.map((c) => ({ v: c, l: c }))}
          wide
        />
        <Select
          value={selMaterialSubclass}
          onChange={(v) => { setSelMaterialSubclass(v); setLiveResult(null) }}
          placeholder="All material subclasses"
          options={subclassOpts.map((c) => ({ v: c, l: c }))}
          wide
        />
        {(selCountry || selSupplier || selMaterialClass || selMaterialSubclass) && (
          <button
            type="button"
            onClick={() => {
              setSelCountry('')
              setSelSupplier('')
              setSelMaterialClass('')
              setSelMaterialSubclass('')
              setLiveResult(null)
            }}
            className="text-xs text-blue-600 hover:underline font-medium ml-auto"
          >
            Clear all
          </button>
        )}
        {showFetchBtn && (
          <button
            type="button"
            onClick={fetchLive}
            disabled={fetchDisabled}
            className="ml-auto px-5 py-2 rounded-lg text-sm font-semibold bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-40 disabled:cursor-not-allowed transition-colors shadow-sm"
          >
            {liveFetching ? 'Fetching…' : (
              riskType === 'overall' ? 'Fetch live overall (all pillars)' : `Fetch live ${riskType === 'financial' ? 'financial' : 'geopolitical'}`
            )}
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat label="Suppliers matching filters" value={filteredRows.length} />
        <Stat
          label={`Elevated (${RISK_TYPES.find((r) => r.id === riskType)?.label ?? 'pillar'} HIGH/CRITICAL)`}
          value={pillarElevatedRows.length}
        />
        <Stat label="Countries" value={new Set(filteredRows.map((r) => r.country)).size} />
        <Stat label="Dominant level" value={dominantLevel} level={typeof dominantLevel === 'string' && dominantLevel !== '—' ? dominantLevel : undefined} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        <div className="lg:col-span-3 bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-4 uppercase tracking-wider">
            {RISK_TYPES.find((r) => r.id === riskType)?.label} distribution
          </h3>
          {chartDistribution ? (
            <RiskBarChart
              distribution={chartDistribution}
              color={RISK_TYPES.find((r) => r.id === riskType)?.color}
              activeLevel={levelFilter}
              onBarClick={(lv) => setLevelFilter((prev) => prev === lv ? '' : lv)}
            />
          ) : liveComponents && Object.values(liveComponents).some((v) => v != null && typeof v === 'number') ? (
            <RiskBarChart components={liveComponents} color={RISK_TYPES.find((r) => r.id === riskType)?.color} />
          ) : (
            <div className="h-64 flex flex-col items-center justify-center text-gray-400 text-sm text-center px-6 gap-2">
              <p>No level data for the current filters.</p>
              {riskType === 'overall' && (
                <p className="text-xs text-gray-500 max-w-md">
                  Click <strong>Sync batch scores</strong> after running{' '}
                  <code className="bg-gray-100 px-1 rounded text-[11px]">python3 -m analytics.run_analytics</code>, or restart the Flask app.
                </p>
              )}
              {showFetchBtn && riskType !== 'overall' && (
                <p className="text-xs">Try narrowing filters or use Fetch live.</p>
              )}
            </div>
          )}
        </div>
        <div className="lg:col-span-2 bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-4 uppercase tracking-wider">KPI components</h3>
          {kpiComponents && kpiComponents.length > 0 ? (
            <KpiPanel components={kpiComponents} />
          ) : liveComponents ? (
            <KpiPanel components={Object.entries(liveComponents).map(([k, v]) => ({
              key: k,
              label: k,
              value: typeof v === 'number' && !Number.isNaN(v) ? v : null,
            }))} />
          ) : (
            <div className="h-48 flex items-center justify-center text-gray-400 text-sm">
              {showFetchBtn ? 'Fetch live for full component breakdown where APIs apply.' : 'No KPI rows for this view.'}
            </div>
          )}
          <div className="mt-2" />
          {null}
        </div>
      </div>

      {liveResult && !liveResult.error && riskType === 'overall' && (
        <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-3">
            Live overall result
            <span className="ml-2 text-xs text-gray-400 font-normal">{typeof liveResult.fetched_at === 'string' ? liveResult.fetched_at : ''}</span>
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Mini label="Overall score" value={liveResult.overall_risk_score != null ? String(liveResult.overall_risk_score) : '—'} />
            <Mini label="Overall level" value={typeof liveResult.overall_risk_level === 'string' ? liveResult.overall_risk_level : '—'} />
            <Mini label="Country" value={typeof liveResult.country === 'string' ? liveResult.country : '—'} />
            <Mini label="Supplier" value={typeof liveResult.supplier_id === 'string' ? liveResult.supplier_id : '—'} />
          </div>
        </div>
      )}

      {liveResult && !liveResult.error && riskType !== 'overall' && (
        <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-3">
            Live fetch result
            <span className="ml-2 text-xs text-gray-400 font-normal">{typeof liveResult.fetched_at === 'string' ? liveResult.fetched_at : new Date().toISOString()}</span>
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            {liveResult.composite_score != null && typeof liveResult.composite_score === 'number' && (
              <Mini label="Composite score" value={liveResult.composite_score.toFixed(1)} />
            )}
            {typeof liveResult.risk_level === 'string' && <Mini label="Risk level" value={liveResult.risk_level} />}
            {typeof liveResult.ticker === 'string' && <Mini label="Ticker" value={liveResult.ticker} />}
            {typeof liveResult.country === 'string' && <Mini label="Country" value={liveResult.country} />}
          </div>
        </div>
      )}
      {liveResult?.error && (
        <div className="bg-red-50 border border-red-200 rounded-xl p-4 text-red-700 text-sm">{liveResult.error}</div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2">
          <SupplierRiskTable
            rows={levelFilter
              ? filteredRows.filter((r) => normalizeLevel(r[levelField]) === levelFilter)
              : pillarElevatedRows}
            riskType={riskType}
            riskLabel={RISK_TYPES.find((r) => r.id === riskType)?.label ?? ''}
            filterTotalCount={filteredRows.length}
            levelFilter={levelFilter}
            onClearLevel={() => setLevelFilter('')}
          />
        </div>
        <div className="space-y-4">
          <PillarKpiTrend riskType={riskType} />
          {methodology && (
            <MethodologyPanel methodology={methodology} activeRisk={METH_KEY[riskType]} />
          )}
        </div>
      </div>
    </div>
  )
}

const PILLAR_TREND_KEYS: Record<RiskTypeId, { key: string; label: string; color: string }[]> = {
  overall: [
    { key: 'avg_overall', label: 'Overall', color: '#0f172a' },
    { key: 'avg_performance', label: 'Operational', color: '#2563eb' },
    { key: 'avg_financial', label: 'Financial', color: '#7c3aed' },
    { key: 'avg_geo', label: 'Geopolitical', color: '#d97706' },
    { key: 'avg_dependency', label: 'Dependency', color: '#dc2626' },
  ],
  performance: [
    { key: 'avg_performance', label: 'Operational', color: '#2563eb' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
  financial: [
    { key: 'avg_financial', label: 'Financial', color: '#7c3aed' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
  geopolitical: [
    { key: 'avg_geo', label: 'Geopolitical', color: '#d97706' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
  dependency: [
    { key: 'avg_dependency', label: 'Dependency', color: '#dc2626' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
}

type SubKpiDef = { key: string; label: string; compField: string; color: string }

const PILLAR_SUB_KPIS: Record<RiskTypeId, SubKpiDef[]> = {
  overall: [],
  performance: [
    { key: 'delivery_risk', label: 'Delivery', compField: 'perf_components', color: '#2563eb' },
    { key: 'quality_risk', label: 'Quality', compField: 'perf_components', color: '#0891b2' },
    { key: 'fill_rate_risk', label: 'Fill Rate', compField: 'perf_components', color: '#059669' },
    { key: 'rejection_risk', label: 'Rejection', compField: 'perf_components', color: '#dc2626' },
  ],
  financial: [
    { key: 'debt_risk', label: 'Debt', compField: 'fin_components', color: '#7c3aed' },
    { key: 'liquidity_risk', label: 'Liquidity', compField: 'fin_components', color: '#2563eb' },
    { key: 'profitability_risk', label: 'Profitability', compField: 'fin_components', color: '#059669' },
    { key: 'volatility_risk', label: 'Volatility', compField: 'fin_components', color: '#d97706' },
  ],
  geopolitical: [
    { key: 'weather_severity_risk', label: 'Weather', compField: 'geo_components', color: '#d97706' },
    { key: 'earthquake_risk', label: 'Earthquake', compField: 'geo_components', color: '#dc2626' },
    { key: 'disaster_alert_risk', label: 'Disasters', compField: 'geo_components', color: '#9333ea' },
    { key: 'news_sentiment_risk', label: 'War', compField: 'geo_components', color: '#0891b2' },
  ],
  dependency: [
    { key: 'spend_concentration_risk', label: 'Spend Conc.', compField: 'dep_components', color: '#dc2626' },
    { key: 'material_single_source_risk', label: 'Single Src.', compField: 'dep_components', color: '#d97706' },
    { key: 'geographic_concentration_risk', label: 'Geo Conc.', compField: 'dep_components', color: '#2563eb' },
    { key: 'spend_volatility_risk', label: 'Volatility', compField: 'dep_components', color: '#7c3aed' },
  ],
}

/* computeSubKpiAvgs removed — sub-KPI data now fetched from stored snapshot trend endpoint */

function PillarKpiTrend({ riskType }: { riskType: RiskTypeId; rows?: SupplierRow[] }) {
  const [pillarData, setPillarData] = useState<Record<string, unknown>[]>([])
  const [kpiData, setKpiData] = useState<Record<string, unknown>[]>([])

  const kpiKeys = PILLAR_TREND_KEYS[riskType]
  const subKpiDefs = PILLAR_SUB_KPIS[riskType]

  const COMP_GROUP_MAP: Record<RiskTypeId, string> = {
    overall: '',
    performance: 'perf_components',
    financial: 'fin_components',
    geopolitical: 'geo_components',
    dependency: 'dep_components',
  }

  useEffect(() => {
    axios
      .get<{ points: Record<string, unknown>[] }>('/api/store/snapshots/trend')
      .then((r) => setPillarData((r.data.points ?? []).slice().reverse()))
      .catch(() => setPillarData([]))

    const group = COMP_GROUP_MAP[riskType]
    if (group) {
      axios
        .get<{ points: Record<string, unknown>[] }>(`/api/store/snapshots/trend/kpis?component_group=${group}`)
        .then((r) => setKpiData((r.data.points ?? []).slice().reverse()))
        .catch(() => setKpiData([]))
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [riskType])

  const hasPillarData = pillarData.length > 0 && pillarData.some((pt) =>
    kpiKeys.some((k) => {
      const v = pt[k.key]
      return v != null && typeof v === 'number' && !Number.isNaN(v)
    })
  )

  const hasKpiData = kpiData.length > 0 && subKpiDefs.length > 0 && kpiData.some((pt) =>
    subKpiDefs.some((d) => {
      const v = pt[`avg_${d.key}`]
      return v != null && typeof v === 'number' && !Number.isNaN(v)
    })
  )

  if (!hasPillarData && !hasKpiData) {
    return (
      <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
        <h3 className="text-sm font-semibold text-gray-500 mb-2 uppercase tracking-wider">KPI Trend</h3>
        <p className="text-xs text-slate-400 text-center py-4">No snapshot data yet. Click &quot;Refresh data&quot; on the overview to start recording.</p>
      </div>
    )
  }

  const pillarChartData = pillarData.map((pt) => {
    const t = String(pt.captured_at || '').slice(0, 16).replace('T', ' ')
    const entry: Record<string, unknown> = { t }
    for (const k of kpiKeys) {
      entry[k.key] = typeof pt[k.key] === 'number' ? Number((pt[k.key] as number).toFixed(1)) : null
    }
    return entry
  })

  const kpiChartData = kpiData.map((pt) => {
    const t = String(pt.captured_at || '').slice(0, 16).replace('T', ' ')
    const entry: Record<string, unknown> = { t }
    for (const d of subKpiDefs) {
      const ak = `avg_${d.key}`
      entry[ak] = typeof pt[ak] === 'number' ? Number((pt[ak] as number).toFixed(1)) : null
    }
    return entry
  })

  return (
    <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm space-y-4">
      <div>
        <h3 className="text-sm font-semibold text-gray-500 mb-1 uppercase tracking-wider">Pillar Score Trend</h3>
        <p className="text-[10px] text-slate-400 mb-2">
          {pillarData.length === 1 ? 'Today\u2019s snapshot' : `${pillarData.length} snapshots`}
        </p>
        <div className="flex flex-wrap gap-x-3 gap-y-1 mb-2">
          {kpiKeys.map((k) => (
            <span key={k.key} className="flex items-center gap-1 text-[10px] text-slate-600">
              <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: k.color }} />
              {k.label}
            </span>
          ))}
        </div>
        {hasPillarData && pillarData.length >= 2 ? (
          <ResponsiveContainer width="100%" height={180}>
            <LineChart data={pillarChartData} margin={{ top: 4, right: 12, bottom: 4, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="t" tick={{ fontSize: 9 }} tickFormatter={(v: string) => (v ? v.slice(5, 11) : '')} />
              <YAxis tick={{ fontSize: 9 }} domain={[0, 'auto']} width={28} />
              <Tooltip contentStyle={{ fontSize: 11, borderRadius: 8, border: '1px solid #e2e8f0' }} />
              {kpiKeys.map((k) => (
                <Line key={k.key} dataKey={k.key} name={k.label} stroke={k.color} strokeWidth={2} dot={pillarData.length <= 10} connectNulls />
              ))}
            </LineChart>
          </ResponsiveContainer>
        ) : hasPillarData ? (
          <div className="grid grid-cols-2 gap-2">
            {kpiKeys.map((k) => {
              const v = pillarData[0]?.[k.key]
              const num = typeof v === 'number' ? v.toFixed(1) : '—'
              return (
                <div key={k.key} className="rounded-lg border border-slate-100 bg-slate-50/80 p-2">
                  <p className="text-[10px] text-slate-500">{k.label}</p>
                  <p className="text-base font-bold tabular-nums" style={{ color: k.color }}>{num}</p>
                </div>
              )
            })}
          </div>
        ) : null}
      </div>

      {subKpiDefs.length > 0 && (
        <div className="border-t border-slate-100 pt-3">
          <h3 className="text-sm font-semibold text-gray-500 mb-1 uppercase tracking-wider">Sub-KPI Trend</h3>
          <p className="text-[10px] text-slate-400 mb-2">
            Individual risk factors stored per snapshot
          </p>
          <div className="flex flex-wrap gap-x-3 gap-y-1 mb-2">
            {subKpiDefs.map((d) => (
              <span key={d.key} className="flex items-center gap-1 text-[10px] text-slate-600">
                <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: d.color }} />
                {d.label}
              </span>
            ))}
          </div>
          {hasKpiData && kpiData.length >= 2 ? (
            <ResponsiveContainer width="100%" height={180}>
              <LineChart data={kpiChartData} margin={{ top: 4, right: 12, bottom: 4, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="t" tick={{ fontSize: 9 }} tickFormatter={(v: string) => (v ? v.slice(5, 11) : '')} />
                <YAxis tick={{ fontSize: 9 }} domain={[0, 'auto']} width={28} />
                <Tooltip contentStyle={{ fontSize: 11, borderRadius: 8, border: '1px solid #e2e8f0' }} />
                {subKpiDefs.map((d) => (
                  <Line key={d.key} dataKey={`avg_${d.key}`} name={d.label} stroke={d.color} strokeWidth={2} dot={kpiData.length <= 10} connectNulls />
                ))}
              </LineChart>
            </ResponsiveContainer>
          ) : hasKpiData ? (
            <div className="grid grid-cols-2 gap-2">
              {subKpiDefs.map((d) => {
                const v = kpiData[0]?.[`avg_${d.key}`]
                const num = typeof v === 'number' ? (v as number).toFixed(1) : '—'
                return (
                  <div key={d.key} className="rounded-lg border border-slate-100 bg-slate-50/80 p-2">
                    <p className="text-[10px] text-slate-500">{d.label}</p>
                    <p className="text-base font-bold tabular-nums" style={{ color: d.color }}>{num}</p>
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="text-[10px] text-slate-400 text-center py-3">Sub-KPI data will appear after the next &quot;Refresh data&quot; run.</p>
          )}
        </div>
      )}
    </div>
  )
}

function strEq(a: string | undefined, b: string): boolean {
  return String(a).trim() === String(b).trim()
}

function Select({
  value,
  onChange,
  placeholder,
  options,
  wide,
}: {
  value: string
  onChange: (v: string) => void
  placeholder: string
  options: { v: string; l: string }[]
  wide?: boolean
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className={`bg-gray-50 border border-gray-200 rounded-lg px-3 py-2 text-sm text-gray-700 focus:ring-2 focus:ring-blue-500 focus:outline-none ${wide ? 'min-w-[200px]' : ''}`}
    >
      <option value="">{placeholder}</option>
      {options.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
    </select>
  )
}

function Stat({ label, value, level }: { label: string; value: string | number; level?: string }) {
  const levelColors: Record<string, string> = {
    LOW: 'text-green-600',
    MEDIUM: 'text-yellow-600',
    HIGH: 'text-orange-600',
    CRITICAL: 'text-red-600',
  }
  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4 shadow-sm">
      <p className="text-xs text-gray-400 mb-1 font-medium">{label}</p>
      <p className={`text-xl font-bold ${level ? (levelColors[level] ?? 'text-gray-800') : 'text-gray-800'}`}>{value}</p>
    </div>
  )
}

function Mini({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-gray-50 rounded-lg p-3">
      <p className="text-xs text-gray-400">{label}</p>
      <p className="text-sm font-semibold text-gray-800">{value}</p>
    </div>
  )
}

function extractAgg(
  rows: SupplierRow[],
  compField: 'perf_components' | 'dep_components' | 'fin_components' | 'geo_components',
  defs: { key: string; label: string }[],
): KpiComponentRow[] {
  const sums: Record<string, number> = {}
  let n = 0
  for (const r of rows) {
    const comp = r[compField]
    if (!comp || typeof comp !== 'object') continue
    const hasAny = defs.some((d) => {
      const x = comp[d.key]
      return x != null && !Number.isNaN(Number(x))
    })
    if (!hasAny) continue
    n++
    for (const d of defs) {
      const x = comp[d.key]
      sums[d.key] = (sums[d.key] || 0) + (x != null && !Number.isNaN(Number(x)) ? Number(x) : 0)
    }
  }
  if (n === 0) return []
  return defs.map((d) => ({ ...d, value: parseFloat(((sums[d.key] || 0) / n).toFixed(1)) }))
}

function scoreFieldNum(row: SupplierRow, field: keyof SupplierRow): number | null {
  const v = row[field]
  if (typeof v === 'number' && !Number.isNaN(v)) return v
  if (v != null && v !== '' && typeof v !== 'object' && !Number.isNaN(Number(v))) return Number(v)
  return null
}

function avgNum(rows: SupplierRow[], field: keyof SupplierRow): number | null {
  const vals: number[] = []
  for (const r of rows) {
    const n = scoreFieldNum(r, field)
    if (n != null) vals.push(n)
  }
  if (!vals.length) return null
  return vals.reduce((a, b) => a + b, 0) / vals.length
}

function topLevel(dist: RiskDist): string {
  if (dist.CRITICAL > 0) return 'CRITICAL'
  if (dist.HIGH > dist.MEDIUM && dist.HIGH > dist.LOW) return 'HIGH'
  if (dist.MEDIUM > 0) return 'MEDIUM'
  return 'LOW'
}

function levelTone(lv: string | undefined | null): string {
  const s = String(lv || '').toUpperCase()
  if (s === 'CRITICAL') return 'text-red-700 bg-red-50'
  if (s === 'HIGH') return 'text-orange-800 bg-orange-50'
  if (s === 'MEDIUM') return 'text-amber-800 bg-amber-50'
  if (s === 'LOW') return 'text-emerald-800 bg-emerald-50'
  return 'text-gray-600 bg-gray-50'
}

function SupplierRiskTable({
  rows,
  riskType,
  riskLabel,
  filterTotalCount,
  levelFilter,
  onClearLevel,
}: {
  rows: SupplierRow[]
  riskType: RiskTypeId
  riskLabel: string
  filterTotalCount?: number
  levelFilter?: string
  onClearLevel?: () => void
}) {
  const sortKey = SORT_SCORE_FIELD[riskType]

  const sorted = useMemo(() => {
    return [...rows].sort((a, b) => {
      const sa = scoreFieldNum(a, sortKey)
      const sb = scoreFieldNum(b, sortKey)
      if (sa != null && sb != null && sa !== sb) return sb - sa
      if (sa != null && sb == null) return -1
      if (sa == null && sb != null) return 1
      return String(a.supplier_id).localeCompare(String(b.supplier_id))
    })
  }, [rows, sortKey])

  const score = (n: number | null | undefined) =>
    n != null && !Number.isNaN(Number(n)) ? Number(n).toFixed(1) : '—'

  return (
    <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm overflow-hidden">
      <div className="flex items-center gap-3 mb-3">
        <h3 className="text-sm font-semibold text-gray-500 uppercase tracking-wider">Supplier table</h3>
        {levelFilter ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-blue-100 px-2.5 py-0.5 text-[11px] font-semibold text-blue-800">
            Showing: {levelFilter}
            <button type="button" onClick={onClearLevel} className="ml-1 text-blue-600 hover:text-blue-800">×</button>
          </span>
        ) : null}
      </div>
      <p className="text-xs text-gray-500 mb-4">
        <strong className="text-gray-700">{sorted.length}</strong> suppliers
        {levelFilter
          ? ` with ${riskLabel} = ${levelFilter}`
          : filterTotalCount != null
            ? ` with ${riskLabel} HIGH or CRITICAL (of ${filterTotalCount} matching filters)`
            : ` matching filters`}. Sorted by <strong className="text-gray-700">{riskLabel}</strong> score (highest first).
        {!levelFilter ? ' Click a bar in the chart to filter by level.' : ''}
      </p>
      <div className="overflow-x-auto rounded-lg border border-gray-100">
        <PillarTable rows={sorted} riskType={riskType} riskLabel={riskLabel} score={score} />
      </div>
    </div>
  )
}

type ColDef = { header: string; scoreKey: keyof SupplierRow; levelKey: keyof SupplierRow }

const PILLAR_COLS: Record<RiskTypeId, ColDef[]> = {
  overall: [
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
    { header: 'Operational', scoreKey: 'performance_risk_score', levelKey: 'performance_risk_level' },
    { header: 'Financial', scoreKey: 'financial_risk_score', levelKey: 'financial_risk_level' },
    { header: 'Geopolitical', scoreKey: 'geopolitical_risk_score', levelKey: 'geopolitical_risk_level' },
    { header: 'Dependency', scoreKey: 'dependency_risk_score', levelKey: 'dependency_risk_level' },
  ],
  performance: [
    { header: 'Operational', scoreKey: 'performance_risk_score', levelKey: 'performance_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
  financial: [
    { header: 'Financial', scoreKey: 'financial_risk_score', levelKey: 'financial_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
  geopolitical: [
    { header: 'Geopolitical', scoreKey: 'geopolitical_risk_score', levelKey: 'geopolitical_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
  dependency: [
    { header: 'Dependency', scoreKey: 'dependency_risk_score', levelKey: 'dependency_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
}

function PillarTable({
  rows,
  riskType,
  score,
}: {
  rows: SupplierRow[]
  riskType: RiskTypeId
  riskLabel?: string
  score: (n: number | null | undefined) => string
}) {
  const cols = PILLAR_COLS[riskType]
  const colSpan = 3 + cols.length * 2 + 1
  return (
    <table className="w-full text-left text-xs">
      <thead className="bg-gray-50 text-[10px] font-bold uppercase tracking-wider text-gray-500">
        <tr>
          <th className="px-3 py-2 sticky left-0 bg-gray-50 z-10 border-r border-gray-100">Supplier</th>
          <th className="px-3 py-2">Name</th>
          <th className="px-3 py-2">Country</th>
          {cols.map((c, i) => (
            <th key={c.scoreKey} colSpan={2} className={`px-3 py-2 ${i === 0 ? 'bg-blue-50/90 ring-1 ring-blue-200/80' : ''}`}>
              {c.header}
            </th>
          ))}
          <th className="px-3 py-2">Materials</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-100">
        {rows.length === 0 ? (
          <tr>
            <td colSpan={colSpan} className="px-3 py-10 text-center text-sm text-gray-500">
              No suppliers match this filter. Try widening filters or another risk category.
            </td>
          </tr>
        ) : null}
        {rows.map((r) => (
          <tr key={r.supplier_id} className="hover:bg-gray-50/80">
            <td className="px-3 py-2 font-mono font-semibold text-gray-900 sticky left-0 bg-white z-[1] border-r border-gray-100">
              {r.supplier_id}
            </td>
            <td className="px-3 py-2 text-gray-800 max-w-[160px] truncate" title={r.supplier_name}>
              {r.supplier_name ?? '\u2014'}
            </td>
            <td className="px-3 py-2 text-gray-700">{r.country ?? '\u2014'}</td>
            {cols.map((c, i) => {
              const v = r[c.scoreKey]
              const lv = r[c.levelKey]
              const primary = i === 0
              return (
                <td key={c.scoreKey} colSpan={2} className={`px-3 py-2 ${primary ? 'bg-blue-50/60' : ''}`}>
                  <span className="tabular-nums font-medium mr-2">{score(typeof v === 'number' ? v : null)}</span>
                  {typeof lv === 'string' && lv ? (
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${levelTone(lv)}`}>{lv}</span>
                  ) : null}
                </td>
              )
            })}
            <td className="px-3 py-2 text-gray-600 max-w-[200px] truncate" title={(r.material_codes ?? []).join(', ')}>
              {(r.material_codes ?? []).length ? (r.material_codes ?? []).slice(0, 4).join(', ') : '\u2014'}
              {(r.material_codes ?? []).length > 4 ? '\u2026' : ''}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
