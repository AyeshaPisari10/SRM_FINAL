import { Fragment } from 'react'
import { scoreTertile, tertileLabel } from './insightDashboardUtils'
import type { SupplierRow } from '../../types/overview'

/**
 * Likelihood ≈ overall risk score tertile; Impact ≈ dependency score tertile (concentration / exposure proxy).
 */
export default function RiskHeatmap33({ rows }: { rows: SupplierRow[] }) {
  const grid: number[][] = [
    [0, 0, 0],
    [0, 0, 0],
    [0, 0, 0],
  ]
  for (const r of rows) {
    const lik = scoreTertile(r.overall_risk_score ?? null)
    const imp = scoreTertile(r.dependency_risk_score ?? null)
    grid[imp][lik]++
  }
  const max = Math.max(1, ...grid.flat())

  const cellBg = (n: number) => {
    const t = n / max
    if (n === 0) return 'bg-slate-50 text-slate-400'
    if (t < 0.25) return 'bg-emerald-100 text-emerald-900'
    if (t < 0.5) return 'bg-amber-100 text-amber-950'
    if (t < 0.75) return 'bg-orange-200 text-orange-950'
    return 'bg-red-300 text-red-950'
  }

  return (
    <div className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-[0_2px_16px_rgba(15,23,42,0.06)]">
      <h3 className="text-xs font-bold uppercase tracking-[0.12em] text-slate-800">Supplier risk heatmap (by count)</h3>
      <p className="mb-4 mt-1 text-[11px] leading-relaxed text-slate-500">
        This is a <span className="font-semibold text-slate-700">count matrix</span>, not a correlation heatmap: each cell is
        how many suppliers fall in one overall-score tertile (row = likelihood) and one dependency-score tertile (column =
        impact). Correlation would measure how two variables move together across suppliers; here we only bucket and count.
      </p>
      <p className="mb-1 text-center text-[9px] font-bold uppercase tracking-wider text-slate-400">Risk impact →</p>
      <div className="grid gap-1" style={{ gridTemplateColumns: 'auto repeat(3, 1fr)' }}>
        <div />
        {[0, 1, 2].map((imp) => (
          <div key={imp} className="pb-1 text-center text-[10px] font-bold uppercase tracking-wide text-slate-500">
            {tertileLabel(imp)}
          </div>
        ))}
        {[2, 1, 0].map((lik) => (
          <Fragment key={lik}>
            <div className="flex items-center pr-2 text-[10px] font-bold uppercase tracking-wide text-slate-500">
              {tertileLabel(lik)}
            </div>
            {[0, 1, 2].map((imp) => (
              <div
                key={imp}
                className={`rounded-lg border border-white/50 py-4 text-center text-sm font-bold tabular-nums ${cellBg(grid[imp][lik])}`}
                title={`Likelihood ${tertileLabel(lik)}, Impact ${tertileLabel(imp)}: ${grid[imp][lik]} suppliers`}
              >
                {grid[imp][lik]}
              </div>
            ))}
          </Fragment>
        ))}
      </div>
      <p className="mt-2 text-center text-[9px] font-semibold uppercase tracking-wider text-slate-400">← Risk likelihood (rows)</p>
    </div>
  )
}
