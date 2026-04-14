import { useCallback, useRef, useState, type FormEvent, type ReactNode } from 'react'
import axios from 'axios'

type ChatRole = 'user' | 'assistant'

/** Short preset list — matches `analytics/nl_analytics.route_rules` where noted. */
export const ASSISTANT_SAMPLE_QUESTIONS: { group: string; label: string; question: string }[] = [
  {
    group: 'Alerts',
    label: 'Open CRITICAL alerts',
    question: 'How many open CRITICAL alerts are there?',
  },
  {
    group: 'Alternates',
    label: 'Alternates for critical suppliers',
    question: 'How many alternates are surfaced for critical suppliers?',
  },
  {
    group: 'Alternates',
    label: 'Ranked alternates for V001',
    question: 'List ranked alternates for supplier V001 — backup suppliers and substitutes.',
  },
  {
    group: 'Portfolio',
    label: 'Portfolio summary',
    question: 'Portfolio summary: supplier count, average risk, and current portfolio risk.',
  },
  {
    group: 'Critical',
    label: 'Critical supplier list',
    question: 'List critical suppliers by overall risk level.',
  },
  {
    group: 'Spend',
    label: 'Spend at risk',
    question: 'What is our spend at risk for high and critical suppliers?',
  },
]

interface Msg {
  role: ChatRole
  text: string
}

export default function AssistantChatCore({ compact = false }: { compact?: boolean }) {
  const [input, setInput] = useState('')
  const [msgs, setMsgs] = useState<Msg[]>([
    {
      role: 'assistant',
      text:
        "Hi — I'm your supply-chain risk assistant.\n\n" +
        'Ask about **open CRITICAL alerts**, **alternate sourcing** for critical suppliers, **portfolio summary**, or **critical supplier lists**. ' +
        'When Azure is configured, you also get a short narrative for alternate-sourcing questions.\n\n' +
        'Review alerts on Overview (**Critical alerts**) or the header bell.',
    },
  ])
  const [busy, setBusy] = useState(false)
  const [presetValue, setPresetValue] = useState('')
  const endRef = useRef<HTMLDivElement>(null)

  const scrollEnd = () => queueMicrotask(() => endRef.current?.scrollIntoView({ behavior: 'smooth' }))

  const send = useCallback(
    async (message: string) => {
      const m = message.trim()
      if (!m || busy) return
      setBusy(true)
      setMsgs((x) => [...x, { role: 'user', text: m }])
      scrollEnd()
      try {
        const r = await axios.post<{
          summary_text?: string
          error?: string
          hint?: string
          query?: string
          result?: unknown
          source?: string
        }>('/api/chat/analytics', { message: m, use_llm_fallback: true }, { timeout: 120000 })
        if (r.data.error && !r.data.summary_text) {
          const hint = r.data.hint ? `\n\n${r.data.hint}` : ''
          setMsgs((x) => [...x, { role: 'assistant', text: r.data.error + hint }])
        } else {
          const fromResult =
            r.data.result != null
              ? JSON.stringify(r.data.result, null, 2).slice(0, 14000)
              : ''
          const body =
            (r.data.summary_text ?? '').trim() ||
            fromResult ||
            (r.data.error ? String(r.data.error) : '') ||
            'No response.'
          setMsgs((x) => [...x, { role: 'assistant', text: body }])
        }
      } catch (e: unknown) {
        const ax = e as { response?: { data?: { error?: string; hint?: string } } }
        const err = ax.response?.data?.error || (e instanceof Error ? e.message : 'Request failed')
        const hint = ax.response?.data?.hint
        setMsgs((x) => [...x, { role: 'assistant', text: err + (hint ? `\n\n${hint}` : '') }])
      } finally {
        setBusy(false)
        scrollEnd()
      }
    },
    [busy],
  )

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    const t = input.trim()
    if (!t) return
    setInput('')
    void send(t)
  }

  const onPickSample = useCallback(
    (value: string) => {
      setPresetValue(value)
      if (!value.trim() || busy) return
      void send(value)
      queueMicrotask(() => setPresetValue(''))
    },
    [busy, send],
  )

  const downloadReport = useCallback(() => {
    if (msgs.length < 2) return
    const lines = [
      'SUPPLY RISK MANAGEMENT — Chat Report',
      `Generated: ${new Date().toISOString()}`,
      '='.repeat(60),
      '',
    ]
    for (const m of msgs) {
      lines.push(`[${m.role.toUpperCase()}]`)
      lines.push(m.text)
      lines.push('')
      lines.push('-'.repeat(40))
      lines.push('')
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `SRM_Chat_Report_${new Date().toISOString().slice(0, 10)}.txt`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }, [msgs])

  return (
    <div className={compact ? 'flex min-h-0 flex-1 flex-col' : 'mx-auto max-w-3xl px-4 py-8 sm:px-6'}>
      {!compact && (
        <h1 className="text-xl font-bold text-slate-900">Assistant</h1>
      )}

      <div
        className={
          compact
            ? 'mt-2 flex min-h-[280px] max-h-[min(60vh,540px)] flex-1 flex-col rounded-xl border border-slate-200 bg-white shadow-sm'
            : 'mt-4 flex max-h-[min(65vh,620px)] flex-col rounded-2xl border border-slate-200 bg-white shadow-sm'
        }
      >
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 scrollbar-thin">
          {msgs.map((m, i) => (
            <div
              key={i}
              className={`rounded-xl px-3 py-2.5 text-sm leading-relaxed ${
                m.role === 'user' ? 'ml-8 bg-slate-900 text-white' : 'mr-6 bg-slate-100 text-slate-800'
              }`}
            >
              <p className="whitespace-pre-wrap">{m.text}</p>
            </div>
          ))}
          <div ref={endRef} />
        </div>
        <div className="border-t border-slate-200 px-2.5 pb-1 pt-2 sm:px-3">
          <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Sample questions
          </label>
          <select
            value={presetValue}
            disabled={busy}
            onChange={(e) => onPickSample(e.target.value)}
            className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2 py-2 text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500/30 disabled:opacity-50"
          >
            <option value="">Choose…</option>
            {(() => {
              const groups = new Map<string, typeof ASSISTANT_SAMPLE_QUESTIONS>()
              for (const row of ASSISTANT_SAMPLE_QUESTIONS) {
                const g = row.group
                if (!groups.has(g)) groups.set(g, [])
                groups.get(g)!.push(row)
              }
              const out: ReactNode[] = []
              for (const [g, items] of groups) {
                out.push(
                  <optgroup key={g} label={g}>
                    {items.map((row) => (
                      <option key={`${g}-${row.label}`} value={row.question}>
                        {row.label}
                      </option>
                    ))}
                  </optgroup>,
                )
              }
              return out
            })()}
          </select>
        </div>
        <form onSubmit={onSubmit} className="flex gap-2 border-t border-slate-200 p-2.5 sm:p-3">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Alerts, alternates, portfolio, critical suppliers…"
            disabled={busy}
            className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/30"
          />
          <button
            type="button"
            disabled={busy || msgs.length < 2}
            onClick={downloadReport}
            title="Download chat transcript"
            className="shrink-0 rounded-xl border border-slate-200 bg-white px-2.5 py-2.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-40"
          >
            ↓
          </button>
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="shrink-0 rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
          >
            {busy ? '…' : 'Send'}
          </button>
        </form>
      </div>
    </div>
  )
}
