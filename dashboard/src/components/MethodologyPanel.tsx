import { useState } from 'react'

interface MethodologyComponent {
  id?: string
  label?: string
  weight?: number | string
  source?: string
  formula?: string
}

interface MethodologyRiskConfig {
  data_source?: string
  overall_weight?: number
  components?: MethodologyComponent[]
  risk_levels?: Record<string, { min: number; max: number }>
}

export default function MethodologyPanel({
  methodology,
  activeRisk,
}: {
  methodology: Record<string, unknown>
  activeRisk: string
}) {
  const [open, setOpen] = useState(false)
  const config = methodology[activeRisk] as MethodologyRiskConfig | undefined
  if (!config) return null

  const components = config.components ?? []
  const levels = config.risk_levels ?? {}
  const hasFormulaCol = components.some((c) => (c as { formula?: string; expression?: string }).formula || (c as { expression?: string }).expression)

  return (
    <div className="bg-white border border-gray-200 rounded-2xl overflow-hidden shadow-sm">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="w-full px-5 py-4 flex items-center justify-between hover:bg-gray-50 transition-colors"
      >
        <span className="text-sm font-semibold text-gray-600">
          How is {activeRisk.charAt(0).toUpperCase() + activeRisk.slice(1)} Risk calculated?
        </span>
        <span className={`text-gray-400 transition-transform ${open ? 'rotate-180' : ''}`}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none"><path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
        </span>
      </button>

      {open && (
        <div className="px-5 pb-5 border-t border-gray-100 pt-4 space-y-5">
          {config.data_source && (
            <div>
              <p className="text-xs text-gray-400 uppercase tracking-wider font-semibold mb-1">Data Source</p>
              <p className="text-sm text-gray-700">{config.data_source}</p>
            </div>
          )}

          {config.overall_weight != null && typeof config.overall_weight === 'number' && (
            <div>
              <p className="text-xs text-gray-400 uppercase tracking-wider font-semibold mb-1">Weight in Overall Risk</p>
              <div className="flex items-center gap-2">
                <div className="h-2 flex-1 bg-gray-100 rounded-full overflow-hidden">
                  <div className="h-full rounded-full bg-blue-500" style={{ width: `${config.overall_weight * 100}%` }} />
                </div>
                <span className="text-sm font-bold text-blue-700">{(config.overall_weight * 100).toFixed(0)}%</span>
              </div>
            </div>
          )}

          {components.length > 0 && (
            <div>
              <p className="text-xs text-gray-400 uppercase tracking-wider font-semibold mb-2">Components</p>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-gray-400 border-b border-gray-100">
                      <th className="text-left py-2 pr-3 font-semibold">Dimension</th>
                      <th className="text-left py-2 pr-3 font-semibold">Weight</th>
                      {components[0]?.source && <th className="text-left py-2 pr-3 font-semibold">Source</th>}
                      {hasFormulaCol ? <th className="text-left py-2 font-semibold">Formula / expression</th> : null}
                    </tr>
                  </thead>
                  <tbody>
                    {components.map((c, i) => (
                      <tr key={i} className="border-b border-gray-50">
                        <td className="py-2 pr-3 text-gray-700 font-medium">
                          {c.label || c.id?.replace(/_/g, ' ').replace(/\b\w/g, (l) => l.toUpperCase())}
                        </td>
                        <td className="py-2 pr-3 text-blue-700 font-mono font-semibold">
                          {typeof c.weight === 'number' ? `${(c.weight * 100).toFixed(0)}%` : c.weight}
                        </td>
                        {c.source && <td className="py-2 pr-3 text-gray-500">{c.source}</td>}
                        {hasFormulaCol ? (
                          <td className="py-2 text-gray-500 font-mono text-[11px] break-all">
                            {(c as { formula?: string; expression?: string }).formula ||
                              (c as { expression?: string }).expression ||
                              ''}
                          </td>
                        ) : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {Object.keys(levels).length > 0 && (
            <div>
              <p className="text-xs text-gray-400 uppercase tracking-wider font-semibold mb-2">Risk Thresholds</p>
              <div className="flex gap-2 flex-wrap">
                {Object.entries(levels).map(([lv, range]) => (
                  <span key={lv} className={`px-3 py-1.5 rounded-lg text-xs font-semibold ${lvStyle(lv)}`}>
                    {lv}: {range.min}–{range.max}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function lvStyle(level: string): string {
  return {
    LOW: 'bg-green-50 text-green-700 border border-green-200',
    MEDIUM: 'bg-yellow-50 text-yellow-700 border border-yellow-200',
    HIGH: 'bg-orange-50 text-orange-700 border border-orange-200',
    CRITICAL: 'bg-red-50 text-red-700 border border-red-200',
  }[level] || 'bg-gray-100 text-gray-500'
}
