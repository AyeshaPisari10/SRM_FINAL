import { useMemo } from 'react'
import type { SupplierRow } from '../types/overview'

const LEVELS = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] as const
type Level = (typeof LEVELS)[number]

const COL_OPTIONS: { id: keyof SupplierRow; label: string }[] = [
  { id: 'financial_risk_level', label: 'Financial level' },
  { id: 'performance_risk_level', label: 'Operational level' },
  { id: 'geopolitical_risk_level', label: 'Geopolitical level' },
  { id: 'dependency_risk_level', label: 'Dependency level' },
]

function normalizeLevel(raw: unknown): Level | '' {
  if (raw == null || raw === '') return ''
  const s = String(raw).trim().toUpperCase()
  if (LEVELS.includes(s as Level)) return s as Level
  return ''
}

function heatColor(count: number, max: number): string {
  if (count === 0) return 'bg-gray-50 text-gray-400'
  const t = max > 0 ? count / max : 0
  if (t < 0.2) return 'bg-blue-50 text-blue-900 border-blue-100'
  if (t < 0.45) return 'bg-blue-100 text-blue-950 border-blue-200'
  if (t < 0.7) return 'bg-amber-100 text-amber-950 border-amber-200'
  return 'bg-red-200 text-red-950 border-red-300'
}

export default function RiskConcentrationMatrix({
  rows,
  columnField,
  onColumnFieldChange,
}: {
  rows: SupplierRow[]
  columnField: keyof SupplierRow
  onColumnFieldChange: (k: keyof SupplierRow) => void
}) {
  const { matrix, max } = useMemo(() => {
    const m: Record<Level, Record<Level, number>> = {} as Record<Level, Record<Level, number>>
    for (const r of LEVELS) {
      m[r] = { LOW: 0, MEDIUM: 0, HIGH: 0, CRITICAL: 0 }
    }
    let maxCell = 0
    for (const r of rows) {
      const rowLv = normalizeLevel(r.overall_risk_level)
      const colLv = normalizeLevel(r[columnField])
      if (!rowLv || !colLv) continue
      m[rowLv][colLv]++
      maxCell = Math.max(maxCell, m[rowLv][colLv])
    }
    return { matrix: m, max: maxCell }
  }, [rows, columnField])

  const colLabel = COL_OPTIONS.find((o) => o.id === columnField)?.label ?? 'Column'

  return (
    <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 mb-4">
        <div>
          <h3 className="text-sm font-bold text-[#0a1a3a]">Exposure concentration</h3>
          <p className="text-[11px] text-gray-500 mt-1 max-w-xl leading-relaxed">
            Supplier counts by <strong>overall</strong> risk level (rows, impact-style) versus a second pillar (columns).
            Darker cells mean more suppliers in that combination.
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <label htmlFor="matrix-col" className="text-[10px] uppercase font-semibold text-gray-400 whitespace-nowrap">
            Columns
          </label>
          <select
            id="matrix-col"
            value={columnField}
            onChange={(e) => onColumnFieldChange(e.target.value as keyof SupplierRow)}
            className="bg-gray-50 border border-gray-200 rounded-lg px-2 py-1.5 text-xs text-gray-800 focus:ring-2 focus:ring-blue-500 focus:outline-none min-w-[160px]"
          >
            {COL_OPTIONS.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-xs border-collapse min-w-[320px]">
          <thead>
            <tr>
              <th className="p-2 text-left text-[10px] uppercase tracking-wide text-gray-400 font-semibold border-b border-gray-100">
                Overall × {colLabel.replace(' level', '')}
              </th>
              {LEVELS.map((lv) => (
                <th
                  key={lv}
                  className="p-2 text-center text-[10px] font-bold text-gray-600 border-b border-gray-100"
                >
                  {lv.slice(0, 3)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {LEVELS.map((rowLv) => (
              <tr key={rowLv}>
                <td className="py-2 pr-3 text-[10px] font-bold text-gray-600 whitespace-nowrap border-b border-gray-50">
                  {rowLv}
                </td>
                {LEVELS.map((colLv) => {
                  const v = matrix[rowLv][colLv]
                  return (
                    <td key={colLv} className="p-1 border-b border-gray-50">
                      <div
                        className={`rounded-lg border text-center py-2 font-semibold tabular-nums ${heatColor(v, max)}`}
                        title={`${rowLv} overall × ${colLv}: ${v} suppliers`}
                      >
                        {v}
                      </div>
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[10px] text-gray-400 mt-3">
        Excludes suppliers missing either overall or selected pillar level.
      </p>
    </div>
  )
}
