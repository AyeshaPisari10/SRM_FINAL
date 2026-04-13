import type { KpiComponentRow, SupplierRow } from '../../types/overview'

export function aggregateComponentAverages(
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
      const x = (comp as Record<string, unknown>)[d.key]
      return x != null && !Number.isNaN(Number(x))
    })
    if (!hasAny) continue
    n++
    for (const d of defs) {
      const x = (comp as Record<string, unknown>)[d.key]
      sums[d.key] = (sums[d.key] || 0) + (x != null && !Number.isNaN(Number(x)) ? Number(x) : 0)
    }
  }
  if (n === 0) return []
  return defs.map((d) => ({ key: d.key, label: d.label, value: parseFloat(((sums[d.key] || 0) / n).toFixed(1)) }))
}
