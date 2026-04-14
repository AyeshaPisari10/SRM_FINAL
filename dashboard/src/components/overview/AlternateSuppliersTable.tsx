import { useEffect, useState } from 'react'
import axios from 'axios'
import type { AlertRecord } from '../../types/api'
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
  production_impact?: string
  suggested_actions: string[]
  confidence_rationale: string
  confidence_0_100?: number
  clarification_questions?: string[]
}

type SynthResult = {
  overview: string
  alternates: Record<string, SynthEntry>
  source: string
}

/**
 * Processed_data supplier used only as a UI demo row: same ID must appear in supplier_master /
 * supplier_material so it can show under alternates for CRITICAL focals. Does not change API or ranking.
 * Real "confidence &lt; threshold → ask human" for recommendations is implemented in
 * analytics/azure_llm.py → critic_agent() vs SRM_CRITIC_CONFIDENCE_THRESHOLD (default 0.6 = 60%).
 */
const DEMO_HIL_ALT_SUPPLIER_ID = 'V999_DEMO'

const DEFAULT_HIL_QUESTIONS = [
  'Which mitigation priority best matches your program goals?',
  'Is live financial/geo refresh required before acting on this supplier?',
] as const

/** Display-only: does not mutate synthesis API results or server state */
function humanLoopPresentation(
  supplierId: string,
  entry: SynthEntry | undefined,
): {
  confidencePctForUi: number | null
  showHumanLoopPanel: boolean
  questions: readonly string[]
} {
  if (supplierId === DEMO_HIL_ALT_SUPPLIER_ID) {
    return {
      confidencePctForUi: 45,
      showHumanLoopPanel: true,
      questions: DEFAULT_HIL_QUESTIONS,
    }
  }
  const c = entry?.confidence_0_100
  if (typeof c === 'number' && !Number.isNaN(c) && c < 60) {
    const raw = entry?.clarification_questions
    const q =
      Array.isArray(raw) && raw.some((s) => String(s).trim())
        ? raw.map((s) => String(s))
        : [...DEFAULT_HIL_QUESTIONS]
    return { confidencePctForUi: c, showHumanLoopPanel: true, questions: q }
  }
  return {
    confidencePctForUi: typeof c === 'number' && !Number.isNaN(c) ? c : null,
    showHumanLoopPanel: false,
    questions: DEFAULT_HIL_QUESTIONS,
  }
}

function scorePct(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  let x = Number(n)
  if (x > 1) x /= 100
  return `${Math.round(Math.max(0, Math.min(1, x)) * 100)}%`
}

export default function AlternateSuppliersTable({
  focalSupplierId,
  focalRow,
  materialCode,
  rowById,
  refreshKey = 0,
  focalAlerts = [],
}: {
  focalSupplierId: string | null
  focalRow: SupplierRow | undefined
  materialCode?: string
  rowById: Map<string, SupplierRow>
  refreshKey?: number
  /** Open alerts for this focal (AUTO/MANUAL) — enriches AI synthesis */
  focalAlerts?: AlertRecord[]
}) {
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [rows, setRows] = useState<AltRow[]>([])
  const [synth, setSynth] = useState<SynthResult | null>(null)
  const [synthLoading, setSynthLoading] = useState(false)
  const [expanded, setExpanded] = useState<string | null>(null)
  const [trackedIds, setTrackedIds] = useState<Set<string>>(new Set())
  /** Local-only: demo walkthrough for HIL panel (nothing sent to API). */
  const [hilDemoBySid, setHilDemoBySid] = useState<
    Record<string, { priority: string; liveRefresh: string; acknowledged: boolean }>
  >({})

  useEffect(() => {
    if (!focalSupplierId) { setRows([]); return }
    let cancel = false
    setLoading(true)
    setErr(null)
    const params = new URLSearchParams()
    params.set('full_pipeline', '1')
    params.set('limit', '40')
    params.set('live_cap', '15')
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

  const pipelineHelp = (
    <div className="space-y-2">
      <p className="text-[10px] leading-snug text-slate-500 border border-slate-100 rounded-lg bg-slate-50/80 px-3 py-2">
        <span className="font-semibold text-slate-600">Strict pipeline: </span>
        Candidates sharing materials are kept only if batch/overview overall risk ≤{' '}
        <span className="font-mono">SRM_ALT_OVERALL_MAX</span> (default 72). Top rows get a{' '}
        <span className="font-semibold">live</span> fin/geo refresh, then a blended score (batch rank + live inverse risk).
        Tune via env: overall cap, <span className="font-mono">SRM_ALT_LIVE_CAP</span>, <span className="font-mono">SRM_ALTERNATE_LIVE_MODE</span>.{' '}
        <span className="font-semibold text-emerald-800">Accept solution</span> saves your choice to SQLite and nudges future ranking.
      </p>
      <p className="text-[10px] leading-snug text-amber-900/90 border border-amber-200 rounded-lg bg-amber-50/90 px-3 py-2">
        <span className="font-semibold">Human-in-the-loop demo (UI only): </span>
        Look for the <span className="font-semibold">DEMO GATE</span> row <span className="font-mono">V999_DEMO</span> (seeded; shares materials e.g. M0001 / M0003) —{' '}
        <span className="font-semibold">45% confidence</span> and amber <span className="font-semibold">Human review</span>.{' '}
        <span className="text-amber-950">Demo path: </span>
        pick a CRITICAL focal → expand its alternates → open <span className="font-mono">V999_DEMO</span> → choose reviewer inputs →{' '}
        <span className="font-semibold">Acknowledge review (demo)</span> (saved in this browser tab only). Real critic gate stays on{' '}
        <span className="font-mono">POST /api/ai/analyze</span> (<span className="font-mono">SRM_CRITIC_CONFIDENCE_THRESHOLD</span> default 0.6).
      </p>
    </div>
  )

  useEffect(() => {
    if (!focalSupplierId) {
      setTrackedIds(new Set())
      return
    }
    let cancel = false
    axios
      .get<{ tracked?: { alternate_supplier_id?: string }[] }>(
        `/api/supplier/${encodeURIComponent(focalSupplierId)}/tracked-alternate`,
      )
      .then((r) => {
        if (cancel) return
        const s = new Set<string>()
        for (const t of r.data.tracked ?? []) {
          const id = String(t.alternate_supplier_id || '').trim()
          if (id) s.add(id)
        }
        setTrackedIds(s)
      })
      .catch(() => {
        if (!cancel) setTrackedIds(new Set())
      })
    return () => {
      cancel = true
    }
  }, [focalSupplierId, refreshKey])

  useEffect(() => {
    if (!focalSupplierId || rows.length === 0) { setSynth(null); return }
    let cancel = false
    setSynthLoading(true)
    axios
      .post<SynthResult>('/api/ai/synthesize/alternates', {
        focal_supplier_id: focalSupplierId,
        focal_alerts: focalAlerts.map((x) => ({
          title: x.title,
          severity: x.severity,
          alert_type: x.alert_type,
          body: x.body,
        })),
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
  }, [focalSupplierId, rows, rowById, refreshKey, focalAlerts])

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
      {pipelineHelp}
      {/* Overview banner */}
      {synth?.overview && (
        <div className="rounded-xl border border-indigo-100 bg-gradient-to-r from-indigo-50/80 to-slate-50/80 px-4 py-3">
          <div className="flex items-center gap-2 mb-1">
            <span className="text-sm">🧠</span>
            <span className="text-[10px] font-bold uppercase tracking-wider text-indigo-600">
              Business strategist synthesis {synth.source === 'llm_synthesizer' ? '' : '(deterministic)'}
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
            const entry = synth?.alternates?.[sid]
            const hil = humanLoopPresentation(sid, entry)
            const confSynth = hil.confidencePctForUi
            const showHumanLoop = hil.showHumanLoopPanel
            const hilQuestions = hil.questions
            const conf = typeof confSynth === 'number' && !Number.isNaN(confSynth)
              ? confSynth / 100
              : (a.pipeline_final_score ?? a.rank_score)
            const liveOv = a.live_risk?.overall_risk_score
            const batchOv = rowById.get(sid)?.overall_risk_score
            const altScore = typeof liveOv === 'number' ? liveOv : typeof batchOv === 'number' ? batchOv : null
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
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-sm font-semibold text-slate-900">{sid}</span>
                          {sid === DEMO_HIL_ALT_SUPPLIER_ID ? (
                            <span className="rounded-md bg-violet-600 px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-white shadow-sm">
                              Demo gate
                            </span>
                          ) : null}
                          {showHumanLoop && sid !== DEMO_HIL_ALT_SUPPLIER_ID ? (
                            <span className="rounded-md bg-amber-200/90 px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-amber-950">
                              Below threshold
                            </span>
                          ) : null}
                        </div>
                        {name && <p className="text-xs text-slate-500 truncate">{name}</p>}
                      </div>
                    </div>

                    <div className="flex items-center gap-4 shrink-0">
                      <div className="text-right">
                        <p className="text-[9px] font-bold uppercase tracking-wider text-slate-400" title="Blend of rank, shared materials, and live risk agreement">
                          Confidence
                        </p>
                        <p
                          className={`text-sm font-bold tabular-nums ${
                            typeof confSynth === 'number' && confSynth < 60 ? 'text-amber-700' : 'text-slate-800'
                          }`}
                        >
                          {typeof confSynth === 'number' && !Number.isNaN(confSynth) ? `${Math.round(confSynth)}%` : scorePct(conf)}
                        </p>
                        {showHumanLoop ? (
                          <span className="mt-0.5 inline-block rounded-md bg-amber-100 px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-amber-900">
                            Human review
                          </span>
                        ) : null}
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
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          axios
                            .post(`/api/supplier/${encodeURIComponent(focalSupplierId)}/tracked-alternate`, {
                              alternate_supplier_id: sid,
                              material_code: materialCode || '',
                              note: 'accepted_solution',
                            })
                            .then(() => {
                              setTrackedIds((prev) => new Set(prev).add(sid))
                            })
                            .catch(() => {})
                        }}
                        disabled={trackedIds.has(sid)}
                        title="Save to SQLite — assistant and ranking use this preference"
                        className="shrink-0 rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-1 text-[10px] font-bold uppercase tracking-wide text-emerald-900 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        {trackedIds.has(sid) ? 'Accepted' : 'Accept solution'}
                      </button>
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

                    {entry?.production_impact && (
                      <div className="rounded-lg border border-amber-100 bg-amber-50/60 px-3 py-2.5">
                        <h4 className="text-[10px] font-bold uppercase tracking-wider text-amber-800 mb-1">
                          Production impact if selected
                        </h4>
                        <p className="text-sm leading-relaxed text-slate-700">{entry.production_impact}</p>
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

                    {showHumanLoop ? (
                      <div
                        className={`rounded-lg border px-3 py-2.5 transition-colors ${
                          hilDemoBySid[sid]?.acknowledged
                            ? 'border-emerald-300 bg-emerald-50/95'
                            : 'border-amber-200 bg-amber-50/95'
                        }`}
                      >
                        <h4
                          className={`text-[10px] font-bold uppercase tracking-wider mb-1 ${
                            hilDemoBySid[sid]?.acknowledged ? 'text-emerald-900' : 'text-amber-900'
                          }`}
                        >
                          Human in the loop (confidence &lt; 60%)
                        </h4>
                        <p className="text-xs leading-relaxed text-amber-950/90 mb-2">
                          Before relying on this alternate, answer the prompts below (aligned with the AI critic gate in{' '}
                          <span className="font-mono">/api/ai/analyze</span> when critic confidence is below{' '}
                          <span className="font-mono">SRM_CRITIC_CONFIDENCE_THRESHOLD</span>, default 0.6).
                        </p>
                        <ol className="list-decimal list-inside space-y-1 text-xs text-amber-950/90 mb-3">
                          {hilQuestions.map((q, i) => (
                            <li key={i}>{q}</li>
                          ))}
                        </ol>
                        <div className="grid gap-2 sm:grid-cols-2">
                          <label className="block text-[10px] font-semibold uppercase tracking-wide text-amber-900/90">
                            Reviewer — mitigation priority
                            <select
                              className="mt-1 w-full rounded-md border border-amber-200 bg-white px-2 py-1.5 text-xs text-slate-800"
                              value={hilDemoBySid[sid]?.priority ?? ''}
                              disabled={hilDemoBySid[sid]?.acknowledged}
                              onChange={(e) =>
                                setHilDemoBySid((prev) => ({
                                  ...prev,
                                  [sid]: {
                                    priority: e.target.value,
                                    liveRefresh: prev[sid]?.liveRefresh ?? '',
                                    acknowledged: false,
                                  },
                                }))
                              }
                            >
                              <option value="">Select…</option>
                              <option value="cost">Cost / TCO</option>
                              <option value="speed">Speed / continuity</option>
                              <option value="quality">Quality / compliance</option>
                              <option value="balanced">Balanced</option>
                            </select>
                          </label>
                          <label className="block text-[10px] font-semibold uppercase tracking-wide text-amber-900/90">
                            Reviewer — live fin/geo refresh
                            <select
                              className="mt-1 w-full rounded-md border border-amber-200 bg-white px-2 py-1.5 text-xs text-slate-800"
                              value={hilDemoBySid[sid]?.liveRefresh ?? ''}
                              disabled={hilDemoBySid[sid]?.acknowledged}
                              onChange={(e) =>
                                setHilDemoBySid((prev) => ({
                                  ...prev,
                                  [sid]: {
                                    priority: prev[sid]?.priority ?? '',
                                    liveRefresh: e.target.value,
                                    acknowledged: false,
                                  },
                                }))
                              }
                            >
                              <option value="">Select…</option>
                              <option value="yes">Required before action</option>
                              <option value="no">Not required</option>
                              <option value="later">Schedule later</option>
                            </select>
                          </label>
                        </div>
                        <button
                          type="button"
                          disabled={
                            hilDemoBySid[sid]?.acknowledged ||
                            !hilDemoBySid[sid]?.priority ||
                            !hilDemoBySid[sid]?.liveRefresh
                          }
                          onClick={() =>
                            setHilDemoBySid((prev) => ({
                              ...prev,
                              [sid]: {
                                priority: prev[sid]?.priority ?? '',
                                liveRefresh: prev[sid]?.liveRefresh ?? '',
                                acknowledged: true,
                              },
                            }))
                          }
                          className="mt-3 w-full rounded-lg bg-amber-800 px-3 py-2 text-xs font-bold uppercase tracking-wide text-white shadow-sm hover:bg-amber-900 disabled:cursor-not-allowed disabled:bg-amber-300 disabled:text-amber-100"
                        >
                          Acknowledge review (demo — this tab only)
                        </button>
                        {hilDemoBySid[sid]?.acknowledged ? (
                          <p className="mt-2 text-center text-xs font-semibold text-emerald-800">
                            ✓ Reviewer sign-off simulated for demo (not sent to server).
                          </p>
                        ) : (
                          <p className="mt-1.5 text-[10px] text-center text-amber-900/80">
                            Pick both fields to enable the button — good for live walkthrough.
                          </p>
                        )}
                        {sid === DEMO_HIL_ALT_SUPPLIER_ID ? (
                          <p className="mt-2 text-[10px] font-semibold text-amber-800 border-t border-amber-200/80 pt-2">
                            Seeded demo row only; ranking and APIs unchanged. Live rows below 60% confidence use critic-style
                            questions from synthesis when provided.
                          </p>
                        ) : null}
                      </div>
                    ) : null}

                    {/* Confidence Rationale */}
                    {entry?.confidence_rationale && (
                      <p className="text-[11px] text-slate-400 italic">{entry.confidence_rationale}</p>
                    )}

                    {/* Fallback if no synth */}
                    {!entry && !synthLoading && (
                      <div className="text-sm text-slate-500">
                        <p>
                          Shared materials with focal:{' '}
                          <span className="font-semibold tabular-nums">{a.shared_material_count ?? '—'}</span>
                        </p>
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
