const PILLARS = [
  { id: 'operational', label: 'Operational (PO / delivery, quality, fill, rejection)', pct: 30, color: 'bg-blue-500' },
  { id: 'financial', label: 'Financial (yfinance + Finnhub, batch file)', pct: 25, color: 'bg-violet-500' },
  { id: 'geopolitical', label: 'Geopolitical (weather, quakes, news, batch file)', pct: 20, color: 'bg-amber-500' },
  { id: 'dependency', label: 'Dependency (concentration, lead time, volatility)', pct: 25, color: 'bg-red-500' },
] as const

export default function OverallWeightsPanel() {
  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4 shadow-sm">
      <h4 className="text-sm font-bold text-[#0a1a3a] mb-3">Four pillars — weights in overall risk</h4>
      <div className="mb-3" />
      <div className="space-y-2">
        {PILLARS.map((p) => (
          <div key={p.id} className="flex items-center gap-3">
            <div className="w-12 text-right text-sm font-bold text-gray-800 tabular-nums">{p.pct}%</div>
            <div className="flex-1 h-2.5 bg-gray-100 rounded-full overflow-hidden">
              <div className={`h-full rounded-full ${p.color}`} style={{ width: `${p.pct}%` }} />
            </div>
            <div className="flex-1 text-xs text-gray-600 min-w-0">{p.label}</div>
          </div>
        ))}
      </div>
      <div className="mt-2" />
    </div>
  )
}
