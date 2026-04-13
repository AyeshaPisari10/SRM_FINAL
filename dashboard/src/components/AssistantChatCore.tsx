import { useCallback, useRef, useState, type FormEvent } from 'react'
import axios from 'axios'

type ChatRole = 'user' | 'assistant'

interface Msg {
  role: ChatRole
  text: string
}

export default function AssistantChatCore({ compact = false }: { compact?: boolean }) {
  const [input, setInput] = useState('')
  const [msgs, setMsgs] = useState<Msg[]>([
    {
      role: 'assistant',
      text: "Hi! I'm your supply-chain risk assistant. Ask me anything — portfolio stats, supplier risks, alerts, alternates, trends, methodology, or any question about your data.",
    },
  ])
  const [busy, setBusy] = useState(false)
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
        }>('/api/chat/analytics', { message: m, use_llm_fallback: true }, { timeout: 120000 })
        if (r.data.error) {
          const hint = r.data.hint ? `\n\n${r.data.hint}` : ''
          setMsgs((x) => [...x, { role: 'assistant', text: r.data.error + hint }])
        } else {
          setMsgs((x) => [
            ...x,
            { role: 'assistant', text: r.data.summary_text || 'No summary returned.' },
          ])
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

  const sendMailReport = useCallback(async () => {
    if (busy) return
    const conversation = msgs
      .map((m) => `[${m.role.toUpperCase()}] ${m.text}`)
      .join('\n\n---\n\n')
    if (!conversation.trim()) return
    setBusy(true)
    try {
      const r = await axios.post<{ ok?: boolean; error?: string; to?: string }>(
        '/api/chat/mail',
        {
          to: 'ayeshapisari@gmail.com',
          subject: '[SRM] Chat Report — ' + new Date().toLocaleDateString(),
          body: `Supply Risk Management — Chat Report\nGenerated: ${new Date().toISOString()}\n\n${conversation}`,
        },
      )
      if (r.data.ok) {
        setMsgs((x) => [...x, { role: 'assistant', text: `Report emailed to ${r.data.to}` }])
      } else {
        setMsgs((x) => [...x, { role: 'assistant', text: r.data.error || 'Mail failed' }])
      }
    } catch (e: unknown) {
      const ax = e as { response?: { data?: { error?: string; hint?: string } } }
      const err = ax.response?.data?.error || 'Mail send failed'
      const hint = ax.response?.data?.hint
      setMsgs((x) => [...x, { role: 'assistant', text: err + (hint ? `\n\n${hint}` : '') }])
    } finally {
      setBusy(false)
      scrollEnd()
    }
  }, [busy, msgs])

  const downloadRiskCsv = useCallback(async () => {
    if (busy) return
    setBusy(true)
    try {
      const r = await axios.get('/api/export/risk-scores.csv', { responseType: 'blob' })
      const url = URL.createObjectURL(r.data)
      const a = document.createElement('a')
      a.href = url
      a.download = `supplier-risk-scores_${new Date().toISOString().slice(0, 10)}.csv`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    } catch (e: unknown) {
      const ax = e as { message?: string }
      setMsgs((x) => [...x, { role: 'assistant', text: ax.message || 'Could not download CSV.' }])
      scrollEnd()
    } finally {
      setBusy(false)
    }
  }, [busy])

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
        <form onSubmit={onSubmit} className="flex gap-2 border-t border-slate-200 p-2.5 sm:p-3">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask anything about suppliers, risks, alerts, methodology…"
            disabled={busy}
            className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/30"
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => void downloadRiskCsv()}
            title="Download supplier risk scores (CSV)"
            className="shrink-0 rounded-xl border border-slate-200 bg-white px-2 py-2.5 text-[10px] font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40"
          >
            CSV
          </button>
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
            type="button"
            disabled={busy || msgs.length < 2}
            onClick={() => void sendMailReport()}
            title="Email conversation to ayeshapisari@gmail.com"
            className="shrink-0 rounded-xl border border-slate-200 bg-white px-2.5 py-2.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-40"
          >
            ✉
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
