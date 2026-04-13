import { useState, useMemo } from 'react'
import type { SupplierRow } from '../types/overview'

const LEVEL_BADGE: Record<string, string> = {
  LOW: 'bg-green-50 text-green-700 border border-green-200',
  MEDIUM: 'bg-yellow-50 text-yellow-700 border border-yellow-200',
  HIGH: 'bg-orange-50 text-orange-700 border border-orange-200',
  CRITICAL: 'bg-red-50 text-red-700 border border-red-200',
}

const COL_HELP: Record<string, string> = {
  supplier_id: 'Internal vendor code from your master data.',
  supplier_name: 'Legal or trading name of the supplier.',
  country: 'Country where the supplier is located (after data cleaning).',
  performance_risk_score: 'Operational risk score (0–100) from PO history: delivery, quality, fill rate, rejections.',
  performance_risk_level: 'Band for operational risk: LOW / MEDIUM / HIGH / CRITICAL from configured thresholds.',
  dependency_risk_score: 'Dependency risk score (0–100): spend concentration, single-source materials, geography, volatility, lead time.',
  dependency_risk_level: 'Band for dependency risk using the same LOW→CRITICAL scale.',
}

type SortKey = keyof SupplierRow | 'supplier_id'

export default function SupplierTable({ rows, totalSourceCount }: { rows: SupplierRow[]; totalSourceCount?: number }) {
  const [sortKey, setSortKey] = useState<SortKey>('performance_risk_score')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')
  const [page, setPage] = useState(0)
  const perPage = 12

  const sorted = useMemo(() => {
    const arr = [...rows]
    arr.sort((a, b) => {
      const va = a[sortKey as keyof SupplierRow] ?? -1
      const vb = b[sortKey as keyof SupplierRow] ?? -1
      if (typeof va === 'string' && typeof vb === 'string') {
        return sortDir === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va)
      }
      const na = Number(va)
      const nb = Number(vb)
      return sortDir === 'asc' ? na - nb : nb - na
    })
    return arr
  }, [rows, sortKey, sortDir])

  const paged = sorted.slice(page * perPage, (page + 1) * perPage)
  const totalPages = Math.ceil(rows.length / perPage)
  const countLabel =
    totalSourceCount != null && totalSourceCount !== rows.length
      ? `${rows.length} of ${totalSourceCount}`
      : `${rows.length}`

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    else { setSortKey(key); setSortDir('desc') }
    setPage(0)
  }

  return (
    <div className="bg-white border border-gray-200 rounded-2xl overflow-hidden shadow-sm">
      <div className="px-5 py-3 border-b border-gray-100">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <h3 className="text-sm font-semibold text-gray-600">Supplier register ({countLabel})</h3>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              disabled={page === 0}
              className="px-3 py-1 text-xs text-gray-500 hover:text-blue-600 disabled:opacity-30 font-medium"
            >
              Prev
            </button>
            <span className="text-xs text-gray-400 px-2">{page + 1} / {totalPages || 1}</span>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
              disabled={page >= totalPages - 1}
              className="px-3 py-1 text-xs text-gray-500 hover:text-blue-600 disabled:opacity-30 font-medium"
            >
              Next
            </button>
          </div>
        </div>
        <p className="text-xs text-gray-500 mt-2 leading-relaxed max-w-4xl">
          <strong className="text-gray-600">What this table shows:</strong> one row per supplier after data cleaning.
          <strong className="text-gray-600"> Operational (Perf)</strong> scores reflect how reliably they execute on POs.
          <strong className="text-gray-600"> Dependency (Dep)</strong> scores reflect how exposed you are if that supplier or lane fails.
          Hover column headers for short definitions.
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-gray-50">
            <tr className="text-xs text-gray-400 uppercase tracking-wider">
              <Th label="Supplier ID" sortKey="supplier_id" k="supplier_id" current={sortKey} dir={sortDir} onClick={toggleSort} />
              <Th label="Name" sortKey="supplier_name" k="supplier_name" current={sortKey} dir={sortDir} onClick={toggleSort} />
              <Th label="Country" sortKey="country" k="country" current={sortKey} dir={sortDir} onClick={toggleSort} />
              <Th label="Perf score" sortKey="performance_risk_score" k="performance_risk_score" current={sortKey} dir={sortDir} onClick={toggleSort} />
              <Th label="Perf level" sortKey="performance_risk_level" k="performance_risk_level" current={sortKey} dir={sortDir} onClick={toggleSort} />
              <Th label="Dep score" sortKey="dependency_risk_score" k="dependency_risk_score" current={sortKey} dir={sortDir} onClick={toggleSort} />
              <Th label="Dep level" sortKey="dependency_risk_level" k="dependency_risk_level" current={sortKey} dir={sortDir} onClick={toggleSort} />
            </tr>
          </thead>
          <tbody>
            {paged.map((r) => (
              <tr key={r.supplier_id} className="border-t border-gray-100 hover:bg-blue-50/40 transition-colors">
                <td className="px-4 py-3 font-mono text-blue-700 text-xs font-semibold">{r.supplier_id}</td>
                <td className="px-4 py-3 text-gray-700 truncate max-w-[180px]">{r.supplier_name}</td>
                <td className="px-4 py-3 text-gray-500">{r.country}</td>
                <td className="px-4 py-3 text-gray-800 font-semibold">{r.performance_risk_score ?? '—'}</td>
                <td className="px-4 py-3"><Badge level={r.performance_risk_level} /></td>
                <td className="px-4 py-3 text-gray-800 font-semibold">{r.dependency_risk_score ?? '—'}</td>
                <td className="px-4 py-3"><Badge level={r.dependency_risk_level} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Th({
  label,
  sortKey,
  k,
  current,
  dir,
  onClick,
}: {
  label: string
  sortKey: SortKey
  k: string
  current: SortKey
  dir: 'asc' | 'desc'
  onClick: (key: SortKey) => void
}) {
  const active = current === sortKey
  const tip = COL_HELP[k] || ''
  return (
    <th
      className="px-4 py-3 text-left cursor-pointer hover:text-gray-600 select-none whitespace-nowrap"
      onClick={() => onClick(sortKey)}
      title={tip}
    >
      <span className="border-b border-dotted border-gray-300">{label}</span>
      {active ? (dir === 'asc' ? ' ↑' : ' ↓') : ''}
    </th>
  )
}

function Badge({ level }: { level?: string }) {
  if (!level) return <span className="text-gray-300">—</span>
  return (
    <span className={`inline-block px-2.5 py-0.5 rounded-md text-[11px] font-semibold ${LEVEL_BADGE[level] || 'text-gray-400'}`}>
      {level}
    </span>
  )
}
