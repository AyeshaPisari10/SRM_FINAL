const FALLBACK = [
  { id: 'operational', label: 'Operational (PO / delivery, quality, fill, rejection)', pct: 30, color: 'bg-blue-500' },
  { id: 'financial', label: 'Financial (yfinance + Finnhub, batch file)', pct: 25, color: 'bg-violet-500' },
  { id: 'geopolitical', label: 'Geopolitical (weather, quakes, news, batch file)', pct: 20, color: 'bg-amber-500' },
  { id: 'dependency', label: 'Dependency (concentration, lead time, volatility)', pct: 25, color: 'bg-red-500' },
] as const

const ID_ORDER = ['performance', 'financial', 'geopolitical', 'dependency'] as const
const ID_LABEL: Record<string, string> = {
  performance: 'Operational (PO / delivery, quality, fill, rejection)',
  financial: 'Financial (yfinance + Finnhub, batch file)',
  geopolitical: 'Geopolitical (weather, quakes, news, batch file)',
  dependency: 'Dependency (concentration, lead time, volatility)',
}
const ID_COLOR: Record<string, string> = {
  performance: 'bg-blue-500',
  financial: 'bg-violet-500',
  geopolitical: 'bg-amber-500',
  dependency: 'bg-red-500',
}

type OverallMethodology = {
  components?: Array<{ id?: string; weight?: number; label?: string }>
}

export default function OverallWeightsPanel({ methodologyOverall }: { methodologyOverall?: OverallMethodology | null }) {
  const comps = methodologyOverall?.components
  const pillars =
    comps && comps.length > 0
      ? ID_ORDER.map((id) => {
          const row = comps.find((c) => c.id === id)
          const w = typeof row?.weight === 'number' ? row.weight : 0
          return {
            id,
            label: row?.label || ID_LABEL[id] || id,
            pct: Math.round(w * 100),
            color: ID_COLOR[id] || 'bg-slate-500',
          }
        })
      : FALLBACK.map((p) => ({ ...p }))

  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4 shadow-sm">
      <h4 className="text-sm font-bold text-[#0a1a3a] mb-1">Four pillars — weights in overall risk</h4>
      <p className="text-[11px] text-gray-500 mb-3">
        Percentages come from <span className="font-mono">po_analytics_rules.json</span> →{' '}
        <span className="font-mono">overall_risk.weights</span> (same as server blend in{' '}
        <span className="font-mono">app.py</span> / overview refresh).
      </p>
      <div className="space-y-2">
        {pillars.map((p) => (
          <div key={p.id} className="flex items-center gap-3">
            <div className="w-12 text-right text-sm font-bold text-gray-800 tabular-nums">{p.pct}%</div>
            <div className="flex-1 h-2.5 bg-gray-100 rounded-full overflow-hidden">
              <div className={`h-full rounded-full ${p.color}`} style={{ width: `${p.pct}%` }} />
            </div>
            <div className="flex-1 text-xs text-gray-600 min-w-0">{p.label}</div>
          </div>
        ))}
      </div>
    </div>
  )
}
