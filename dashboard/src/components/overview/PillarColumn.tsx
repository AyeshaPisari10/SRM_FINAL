import MiniRiskBars from './MiniRiskBars'
import type { RiskDist } from '../../types/overview'

export default function PillarColumn({
  title,
  subtitle,
  accent,
  metrics,
  insight,
  dist,
}: {
  title: string
  subtitle?: string
  accent: string
  metrics: { label: string; value: string }[]
  insight: string
  dist: RiskDist
}) {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col min-h-[320px]">
      <div className="flex items-start justify-between gap-2 mb-3">
        <div className="min-w-0">
          <h3 className="text-sm font-bold text-slate-900 tracking-tight">{title}</h3>
          {subtitle ? <p className="text-[11px] text-slate-500 mt-0.5">{subtitle}</p> : null}
        </div>
        <span className="w-1.5 h-10 rounded-full shrink-0" style={{ backgroundColor: accent }} aria-hidden />
      </div>
      <dl className="space-y-1.5 mb-1">
        {metrics.map((m) => (
          <div key={m.label} className="flex justify-between gap-3 text-xs">
            <dt className="text-slate-500 shrink-0">{m.label}</dt>
            <dd className="font-semibold text-slate-900 tabular-nums text-right">{m.value}</dd>
          </div>
        ))}
      </dl>
      <MiniRiskBars dist={dist} color={accent} />
      <div className="mt-auto pt-4 border-t border-slate-100">
        <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1.5">Insight</p>
        <p className="text-xs text-slate-700 leading-relaxed">{insight}</p>
      </div>
    </div>
  )
}
