import { Bar, BarChart, ResponsiveContainer, XAxis, YAxis } from 'recharts'
import type { RiskDist } from '../../types/overview'

const ORDER = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] as const

const SHORT: Record<(typeof ORDER)[number], string> = {
  LOW: 'Low',
  MEDIUM: 'Med',
  HIGH: 'High',
  CRITICAL: 'Crit',
}

export default function MiniRiskBars({ dist, color }: { dist: RiskDist; color: string }) {
  const data = ORDER.map((k) => ({ name: SHORT[k], v: dist[k] || 0 }))
  const max = Math.max(1, ...data.map((d) => d.v))
  return (
    <div className="h-20 w-full mt-2">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 2, right: 0, left: -28, bottom: 0 }}>
          <XAxis dataKey="name" tick={{ fontSize: 9, fill: '#64748b' }} axisLine={false} tickLine={false} />
          <YAxis hide domain={[0, max]} />
          <Bar dataKey="v" fill={color} radius={[3, 3, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
