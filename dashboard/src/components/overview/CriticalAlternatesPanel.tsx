import { useEffect, useMemo, useState } from 'react'
import AlternateSuppliersTable from './AlternateSuppliersTable'
import type { AlertRecord } from '../../types/api'
import type { SupplierRow } from '../../types/overview'

function normLevel(raw: unknown): string {
  if (raw == null || raw === '') return ''
  const s = String(raw).trim().toUpperCase()
  if (['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].includes(s)) return s
  return ''
}

function scoreNum(row: SupplierRow, field: keyof SupplierRow): number | null {
  const v = row[field]
  if (typeof v === 'number' && !Number.isNaN(v)) return v
  if (v != null && v !== '' && typeof v !== 'object' && !Number.isNaN(Number(v))) return Number(v)
  return null
}

function riskBadge(level: string): string {
  switch (level) {
    case 'CRITICAL': return 'bg-rose-100 text-rose-800'
    case 'HIGH': return 'bg-amber-100 text-amber-900'
    case 'MEDIUM': return 'bg-yellow-100 text-yellow-900'
    case 'LOW': return 'bg-emerald-100 text-emerald-800'
    default: return 'bg-slate-100 text-slate-700'
  }
}

export default function CriticalAlternatesPanel({
  filteredRows,
  rowById,
  refreshKey = 0,
  openAlertsForPortfolio,
}: {
  filteredRows: SupplierRow[]
  rowById: Map<string, SupplierRow>
  refreshKey?: number
  /** Open alerts (AUTO + MANUAL) for matching focal suppliers — passed into alternate AI synthesis */
  openAlertsForPortfolio?: AlertRecord[]
}) {
  const [expandedFocal, setExpandedFocal] = useState<string | null>(null)

  const criticalSorted = useMemo(() => {
    return filteredRows
      .filter((r) => normLevel(r.overall_risk_level) === 'CRITICAL')
      .sort((a, b) => {
        const sa = scoreNum(a, 'overall_risk_score')
        const sb = scoreNum(b, 'overall_risk_score')
        if (sa != null && sb != null && sa !== sb) return sb - sa
        if (sa != null && sb == null) return -1
        if (sa == null && sb != null) return 1
        return String(a.supplier_id).localeCompare(String(b.supplier_id))
      })
  }, [filteredRows])

  const focals = useMemo(() => criticalSorted.map((x) => x.supplier_id), [criticalSorted])

  const alertsByFocal = useMemo(() => {
    const m = new Map<string, AlertRecord[]>()
    for (const a of openAlertsForPortfolio ?? []) {
      const sid = String(a.supplier_id || '').trim()
      if (!sid) continue
      const prev = m.get(sid) ?? []
      prev.push(a)
      m.set(sid, prev)
    }
    return m
  }, [openAlertsForPortfolio])

  useEffect(() => {
    setExpandedFocal((cur) => (cur && focals.includes(cur) ? cur : null))
  }, [focals])

  if (focals.length === 0) {
    return (
      <div
        id="alternate-suppliers"
        className="scroll-mt-4 rounded-2xl border border-slate-200/90 bg-white shadow-[0_4px_24px_rgba(15,23,42,0.06)] overflow-hidden"
      >
        <div className="flex items-center gap-3 border-b border-slate-100 px-5 py-4">
          <h2 className="text-xs font-bold uppercase tracking-[0.18em] text-slate-800">Alternates</h2>
          <span className="inline-flex min-h-5 min-w-5 items-center justify-center rounded-full bg-indigo-600 px-1.5 text-[10px] font-bold tabular-nums text-white">0</span>
        </div>
        <div className="px-5 py-8 text-center text-sm text-slate-400">No critical suppliers in the current filters — no alternates to rank.</div>
      </div>
    )
  }

  return (
    <section
      id="alternate-suppliers"
      className="scroll-mt-4 rounded-2xl border border-slate-200/90 bg-white shadow-[0_4px_24px_rgba(15,23,42,0.06)] overflow-hidden"
    >
      <div className="border-b border-slate-100 px-5 py-4">
        <div className="flex items-center gap-3">
          <h2 className="text-xs font-bold uppercase tracking-[0.18em] text-slate-800">Alternates</h2>
          <span className="inline-flex min-h-5 min-w-5 items-center justify-center rounded-full bg-indigo-600 px-1.5 text-[10px] font-bold tabular-nums text-white">
            {focals.length}
          </span>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-slate-500">
          One row per <span className="font-semibold text-slate-700">CRITICAL</span> supplier in your current filters. Ranked alternates use shared materials, overview risk, and a live risk pass on top candidates (
          <span className="font-mono">full_pipeline</span>
          ). Use <span className="font-semibold text-emerald-800">Accept solution</span> to save a preferred alternate in the database; the assistant and ranking use it on the next refresh.
        </p>
      </div>

      <div className="max-h-[520px] overflow-y-auto scrollbar-thin">
        <table className="w-full text-left text-sm">
          <thead className="sticky top-0 z-10 bg-slate-50/95 backdrop-blur-sm">
            <tr className="border-b border-slate-100 text-[10px] font-bold uppercase tracking-wider text-slate-500">
              <th className="py-2.5 pl-5 pr-2">Focal Supplier</th>
              <th className="px-2 py-2.5">Risk</th>
              <th className="px-2 py-2.5">Score</th>
              <th className="px-2 py-2.5 pr-5">Level</th>
            </tr>
          </thead>
          <tbody>
            {focals.map((fid) => {
              const row = rowById.get(fid)
              const level = normLevel(row?.overall_risk_level)
              const overall = row ? scoreNum(row, 'overall_risk_score') : null
              const isExpanded = expandedFocal === fid

              return (
                <FocalTableRow
                  key={fid}
                  fid={fid}
                  name={row?.supplier_name}
                  level={level}
                  score={overall}
                  isExpanded={isExpanded}
                  onToggle={() => setExpandedFocal(isExpanded ? null : fid)}
                  row={row}
                  rowById={rowById}
                  refreshKey={refreshKey}
                  focalAlerts={alertsByFocal.get(fid) ?? []}
                />
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function FocalTableRow({
  fid,
  name,
  level,
  score,
  isExpanded,
  onToggle,
  row,
  rowById,
  refreshKey,
  focalAlerts,
}: {
  fid: string
  name?: string
  level: string
  score: number | null
  isExpanded: boolean
  onToggle: () => void
  row: SupplierRow | undefined
  rowById: Map<string, SupplierRow>
  refreshKey: number
  focalAlerts: AlertRecord[]
}) {
  const badge = riskBadge(level)

  return (
    <>
      <tr
        onClick={onToggle}
        className={`cursor-pointer border-b border-slate-50 transition-colors hover:bg-slate-50 ${isExpanded ? 'bg-slate-50/80' : ''}`}
      >
        <td className="py-3 pl-5 pr-2">
          <p className="font-mono text-xs font-semibold text-slate-900">{fid}</p>
          {name && <p className="mt-0.5 text-[11px] text-slate-500 leading-tight break-words">{name}</p>}
        </td>
        <td className="px-2 py-3">
          <span className={`inline-block rounded px-1.5 py-0.5 text-[9px] font-bold uppercase ${badge}`}>{level || '—'}</span>
        </td>
        <td className="px-2 py-3 text-xs font-semibold tabular-nums text-slate-800">
          {score != null ? score.toFixed(1) : '—'}
        </td>
        <td className="px-2 py-3 pr-5">
          <svg
            className={`h-4 w-4 text-slate-400 transition-transform ${isExpanded ? 'rotate-180' : ''}`}
            fill="none" viewBox="0 0 24 24" stroke="currentColor"
          >
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
          </svg>
        </td>
      </tr>
      {isExpanded && (
        <tr>
          <td colSpan={4} className="border-b border-slate-100 bg-slate-50/60 px-5 py-4">
            <AlternateSuppliersTable
              focalSupplierId={fid}
              focalRow={row}
              rowById={rowById}
              refreshKey={refreshKey}
              focalAlerts={focalAlerts}
            />
          </td>
        </tr>
      )}
    </>
  )
}
