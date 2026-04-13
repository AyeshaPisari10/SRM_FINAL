import type { KpiComponentRow } from '../types/overview'

export default function KpiPanel({ components }: { components: KpiComponentRow[] }) {
  if (!components || components.length === 0) {
    return <p className="text-gray-400 text-sm">No component data</p>
  }

  return (
    <div className="space-y-4">
      {components.map((c) => {
        const missing = c.value == null || Number.isNaN(Number(c.value))
        const num = missing ? null : Number(c.value)
        return (
          <div key={c.key || c.label}>
            <div className="flex items-center justify-between mb-1.5">
              <span className="text-xs text-gray-500 font-medium">{c.label}</span>
              <span className="text-xs font-bold text-gray-800">
                {missing ? '—' : (
                  <>
                    {num!.toFixed(1)}
                    <span className="text-gray-400 font-normal">/100</span>
                  </>
                )}
              </span>
            </div>
            <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
              {!missing && (
                <div
                  className="h-full rounded-full transition-all duration-700"
                  style={{
                    width: `${Math.min(100, Math.max(2, num!))}%`,
                    background: barColor(num!),
                  }}
                />
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}

function barColor(val: number): string {
  if (val >= 55) return '#dc2626'
  if (val >= 35) return '#ea580c'
  if (val >= 15) return '#ca8a04'
  return '#16a34a'
}
