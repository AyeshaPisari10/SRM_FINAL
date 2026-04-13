import { useEffect, useState } from 'react'
import axios from 'axios'
import type { SupplierRow } from '../../types/overview'

type AltRow = {
  supplier_id?: string
  supplier_name?: string
  shared_material_count?: number
  pipeline_final_score?: number
  rank_score?: number
  country?: string
  live_risk?: { overall_risk_score?: number | null }
}

type SynthEntry = {
  recommendation: string
  business_impact: string
  suggested_actions: string[]
  confidence_rationale: string
}

type SynthResult = {
  overview: string
  alternates: Record<string, SynthEntry>
  source: string
}

function scorePct(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  let x = Number(n)
  if (x > 1) x /= 100
  return `${Math.round(Math.max(0, Math.min(1, x)) * 100)}%`
}

function riskBadge(score: number | null | undefined): { label: string; cls: string } {
  if (score == null) return { label: '—', cls: 'bg-slate-100 text-slate-600' }
  if (score >= 34) return { label: 'CRITICAL', cls: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200' }
  if (score >= 25) return { label: 'HIGH', cls: 'bg-amber-50 text-amber-800 ring-1 ring-amber-200' }
  if (score >= 15) return { label: 'MEDIUM', cls: 'bg-yellow-50 text-yellow-800 ring-1 ring-yellow-200' }
  return { label: 'LOW', cls: 'bg-emerald-50 text-emerald-800 ring-1 ring-emerald-200' }
}

export default function AlternateSuppliersTable({
  focalSupplierId,
  focalRow,
  materialCode,
  rowById,
  refreshKey = 0,
}: {
  focalSupplierId: string | null
  focalRow: SupplierRow | undefined
  materialCode?: string
  rowById: Map<string, SupplierRow>
  refreshKey?: number
}) {
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [rows, setRows] = useState<AltRow[]>([])
  const [synth, setSynth] = useState<SynthResult | null>(null)
  const [synthLoading, setSynthLoading] = useState(false)
  const [expanded, setExpanded] = useState<string | null>(null)

  useEffect(() => {
    if (!focalSupplierId) { setRows([]); return }
    let cancel = false
    setLoading(true)
    setErr(null)
    const params = new URLSearchParams()
    params.set('full_pipeline', '1')
    params.set('limit', '12')
    params.set('explain', '1')
    if (materialCode) params.set('material_code', materialCode)
    axios
      .get<{ alternates?: AltRow[] }>(
        `/api/supplier/${encodeURIComponent(focalSupplierId)}/alternates?${params.toString()}`,
      )
      .then((r) => {
        if (cancel) return
        setRows(Array.isArray(r.data.alternates) ? r.data.alternates : [])
      })
      .catch((e) => {
        if (!cancel) {
          setErr(e?.response?.data?.error || e?.message || 'Failed to load alternates')
          setRows([])
        }
      })
      .finally(() => { if (!cancel) setLoading(false) })
    return () => { cancel = true }
  }, [focalSupplierId, materialCode, refreshKey])

  useEffect(() => {
    if (!focalSupplierId || rows.length === 0) { setSynth(null); return }
    let cancel = false
    setSynthLoading(true)
    axios
      .post<SynthResult>('/api/ai/synthesize/alternates', {
        focal_supplier_id: focalSupplierId,
        alternates: rows.map((a) => ({
          supplier_id: a.supplier_id,
          supplier_name: a.supplier_name || rowById.get(String(a.supplier_id || ''))?.supplier_name || '',
          pipeline_final_score: a.pipeline_final_score,
          rank_score: a.rank_score,
          shared_material_count: a.shared_material_count,
          country: a.country,
          live_risk: a.live_risk,
        })),
      })
      .then((r) => { if (!cancel) setSynth(r.data) })
      .catch(() => { if (!cancel) setSynth(null) })
      .finally(() => { if (!cancel) setSynthLoading(false) })
    return () => { cancel = true }
  }, [focalSupplierId, rows, rowById, refreshKey])

  if (!focalSupplierId) {
    return (
      <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50/80 px-4 py-8 text-center text-sm text-slate-500">
        No focal supplier selected.
      </div>
    )
  }

  const focalScore = typeof focalRow?.overall_risk_score === 'number' ? focalRow.overall_risk_score : null

  return (
    <div className="space-y-4">
      {/* Overview banner */}
      {synth?.overview && (
        <div className="rounded-xl border border-indigo-100 bg-gradient-to-r from-indigo-50/80 to-slate-50/80 px-4 py-3">
          <div className="flex items-center gap-2 mb-1">
            <span className="text-sm">🧠</span>
            <span className="text-[10px] font-bold uppercase tracking-wider text-indigo-600">
              AI Synthesis {synth.source === 'llm_synthesizer' ? '' : '(deterministic)'}
            </span>
          </div>
          <p className="text-sm leading-relaxed text-slate-700">{synth.overview}</p>
        </div>
      )}

      {loading && (
        <div className="flex items-center gap-2 py-4">
          <div className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-500" />
          <span className="text-sm text-slate-500">Loading alternates…</span>
        </div>
      )}
      {err && <p className="text-sm text-rose-600 py-2">{err}</p>}
      {!loading && !err && rows.length === 0 && (
        <p className="text-sm text-slate-500 py-2">No alternates returned.</p>
      )}

      {/* Alternate cards */}
      {!loading && rows.length > 0 && (
        <div className="space-y-3">
          {rows.map((a) => {
            const sid = String(a.supplier_id || '')
            const name = rowById.get(sid)?.supplier_name || a.supplier_name || ''
            const conf = a.pipeline_final_score ?? a.rank_score
            const liveOv = a.live_risk?.overall_risk_score
            const batchOv = rowById.get(sid)?.overall_risk_score
            const altScore = typeof liveOv === 'number' ? liveOv : typeof batchOv === 'number' ? batchOv : null
            const badge = riskBadge(altScore)
            const entry = synth?.alternates?.[sid]
            const isExpanded = expanded === sid

            const delta = focalScore != null && altScore != null ? focalScore - Number(altScore) : null

            return (
              <div
                key={sid}
                className="rounded-xl border border-slate-200 bg-white shadow-sm transition-all hover:shadow-md"
              >
                <button
                  type="button"
                  onClick={() => setExpanded(isExpanded ? null : sid)}
                  className="w-full text-left px-4 py-3"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-100 text-xs font-bold text-slate-700">
                        #{rows.indexOf(a) + 1}
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-sm font-semibold text-slate-900">{sid}</span>
                          <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold ${badge.cls}`}>
                            {badge.label}
                          </span>
                        </div>
                        {name && <p className="text-xs text-slate-500 truncate">{name}</p>}
                      </div>
                    </div>

                    <div className="flex items-center gap-4 shrink-0">
                      <div className="text-right">
                        <p className="text-[9px] font-bold uppercase tracking-wider text-slate-400">Confidence</p>
                        <p className="text-sm font-bold tabular-nums text-slate-800">{scorePct(conf)}</p>
                      </div>
                      {delta != null && (
                        <div className="text-right group relative">
                          <p className="text-[9px] font-bold uppercase tracking-wider text-slate-400">Risk Delta</p>
                          <p className={`text-sm font-bold tabular-nums ${delta >= 0 ? 'text-emerald-600' : 'text-rose-600'}`}>
                            {delta >= 0 ? '↓' : '↑'} {Math.abs(delta).toFixed(1)} pts
                          </p>
                          <div className="absolute bottom-full right-0 mb-1 hidden group-hover:block z-20 w-56 rounded-lg bg-slate-800 px-3 py-2 text-[11px] leading-relaxed text-white shadow-lg">
                            {delta >= 0
                              ? `This alternate has a risk score ${Math.abs(delta).toFixed(1)} points lower than the focal supplier — switching would reduce your overall risk exposure.`
                              : `This alternate has a risk score ${Math.abs(delta).toFixed(1)} points higher than the focal supplier.`}
                            <div className="absolute top-full right-4 border-4 border-transparent border-t-slate-800" />
                          </div>
                        </div>
                      )}
                      <div className="text-right">
                        <p className="text-[9px] font-bold uppercase tracking-wider text-slate-400">Materials</p>
                        <p className="text-sm font-semibold tabular-nums text-slate-800">
                          {a.shared_material_count ?? '—'}
                        </p>
                      </div>
                      <svg
                        className={`h-4 w-4 text-slate-400 transition-transform ${isExpanded ? 'rotate-180' : ''}`}
                        fill="none" viewBox="0 0 24 24" stroke="currentColor"
                      >
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                      </svg>
                    </div>
                  </div>
                </button>

                {isExpanded && (
                  <div className="border-t border-slate-100 px-4 py-4 space-y-4">
                    {/* AI Recommendation */}
                    {entry?.recommendation && (
                      <div>
                        <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-500 mb-1">
                          Recommendation
                        </h4>
                        <p className="text-sm leading-relaxed text-slate-700">{entry.recommendation}</p>
                      </div>
                    )}

                    {/* Business Impact */}
                    {entry?.business_impact && (
                      <div className="rounded-lg bg-gradient-to-r from-blue-50 to-indigo-50/50 px-3 py-2.5">
                        <h4 className="text-[10px] font-bold uppercase tracking-wider text-blue-600 mb-1">
                          Business Impact
                        </h4>
                        <p className="text-sm leading-relaxed text-slate-700">{entry.business_impact}</p>
                      </div>
                    )}

                    {/* Suggested Actions */}
                    {entry?.suggested_actions && entry.suggested_actions.length > 0 && (
                      <div>
                        <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-500 mb-2">
                          Suggested Actions
                        </h4>
                        <div className="space-y-1.5">
                          {entry.suggested_actions.map((act, i) => (
                            <div key={i} className="flex items-start gap-2">
                              <span className="flex h-5 w-5 items-center justify-center rounded-full bg-emerald-100 text-[10px] font-bold text-emerald-700 shrink-0">
                                {i + 1}
                              </span>
                              <p className="text-xs leading-relaxed text-slate-700 pt-0.5">{act}</p>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Confidence Rationale */}
                    {entry?.confidence_rationale && (
                      <p className="text-[11px] text-slate-400 italic">{entry.confidence_rationale}</p>
                    )}

                    {/* Fallback if no synth */}
                    {!entry && !synthLoading && (
                      <div className="text-sm text-slate-500">
                        {altScore != null ? (
                          <p>
                            Overall risk: <span className="font-semibold">{Number(altScore).toFixed(1)}</span>
                            {delta != null && delta > 0 && ` — ${delta.toFixed(1)} pts lower than focal`}
                          </p>
                        ) : (
                          <p>Risk score comparison not available.</p>
                        )}
                      </div>
                    )}

                    {synthLoading && !entry && (
                      <div className="flex items-center gap-2">
                        <div className="h-3 w-3 animate-spin rounded-full border-2 border-slate-200 border-t-indigo-400" />
                        <span className="text-xs text-slate-400">Generating AI recommendations…</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
