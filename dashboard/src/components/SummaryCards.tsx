import type { RiskDist } from '../types/overview'

const LEVEL_COLORS: Record<keyof RiskDist, { bg: string; bar: string; text: string; border: string }> = {
  LOW: { bg: 'bg-green-50', bar: 'bg-green-500', text: 'text-green-700', border: 'border-green-200' },
  MEDIUM: { bg: 'bg-yellow-50', bar: 'bg-yellow-500', text: 'text-yellow-700', border: 'border-yellow-200' },
  HIGH: { bg: 'bg-orange-50', bar: 'bg-orange-500', text: 'text-orange-700', border: 'border-orange-200' },
  CRITICAL: { bg: 'bg-red-50', bar: 'bg-red-500', text: 'text-red-700', border: 'border-red-200' },
}

export default function SummaryCards({
  totalSuppliers,
  totalCountries,
  totalMaterials,
  riskDistribution,
  distributionTitle = 'Risk distribution',
}: {
  totalSuppliers: number
  totalCountries: number
  totalMaterials: number
  riskDistribution: RiskDist
  distributionTitle?: string
}) {
  const total = Object.values(riskDistribution).reduce((a, b) => a + b, 0)

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-3">
        <StatCard label="Suppliers" value={totalSuppliers} color="blue" />
        <StatCard label="Countries" value={totalCountries} color="indigo" />
        <StatCard label="Materials" value={totalMaterials} color="violet" />
      </div>

      <div className="bg-white border border-gray-200 rounded-xl p-5 shadow-sm">
        <h4 className="text-xs text-gray-400 uppercase tracking-wider font-semibold mb-4">{distributionTitle}</h4>
        <div className="space-y-3">
          {(['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] as const).map((level) => {
            const count = riskDistribution[level] || 0
            const pct = total > 0 ? (count / total * 100) : 0
            const c = LEVEL_COLORS[level]
            return (
              <div key={level}>
                <div className="flex items-center justify-between mb-1">
                  <span className={`text-xs font-semibold ${c.text}`}>{level}</span>
                  <span className="text-xs text-gray-500">{count} ({pct.toFixed(0)}%)</span>
                </div>
                <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
                  <div
                    className={`h-full rounded-full ${c.bar} transition-all duration-700`}
                    style={{ width: `${Math.max(pct, 1)}%` }}
                  />
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function StatCard({ label, value, color }: { label: string; value: number; color: 'blue' | 'indigo' | 'violet' }) {
  const colors = {
    blue: 'from-blue-500 to-blue-600',
    indigo: 'from-indigo-500 to-indigo-600',
    violet: 'from-violet-500 to-violet-600',
  }
  return (
    <div className={`bg-gradient-to-br ${colors[color]} rounded-xl p-4 text-center text-white shadow-sm`}>
      <p className="text-2xl font-bold">{value}</p>
      <p className="text-xs text-white/70 mt-0.5">{label}</p>
    </div>
  )
}
