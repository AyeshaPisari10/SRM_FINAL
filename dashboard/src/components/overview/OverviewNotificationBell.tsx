import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import axios from 'axios'
import type { AlertRecord } from '../../types/api'
import { alertDescriptionSnippet } from '../../utils/alertDisplay'

function relTime(iso: string | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const sec = Math.max(0, (Date.now() - d.getTime()) / 1000)
  if (sec < 60) return 'just now'
  if (sec < 3600) return `${Math.floor(sec / 60)}m ago`
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`
  return `${Math.floor(sec / 86400)}d ago`
}

function severityClass(sev: string | null): string {
  const s = (sev || '').toLowerCase()
  if (s === 'critical' || s === 'high') return 'bg-red-500/20 text-red-200'
  if (s === 'medium') return 'bg-amber-500/20 text-amber-100'
  return 'bg-slate-600 text-slate-200'
}

export default function OverviewNotificationBell({ openCount, refreshKey }: { openCount: number; refreshKey?: number }) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<AlertRecord[]>([])
  const wrapRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('click', onDoc)
    return () => document.removeEventListener('click', onDoc)
  }, [])

  useEffect(() => {
    if (!open) return
    let cancel = false
    axios
      .get<{ alerts: AlertRecord[] }>('/api/alerts?status=open&limit=8&severity=critical&exclude_types=MANUAL')
      .then((r) => {
        if (!cancel) setItems(r.data.alerts ?? [])
      })
      .catch(() => {
        if (!cancel) setItems([])
      })
    return () => {
      cancel = true
    }
  }, [open, openCount, refreshKey])

  return (
    <div className="relative" ref={wrapRef}>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
        className="relative flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-slate-700 shadow-sm hover:bg-slate-100 transition-colors"
        aria-expanded={open}
        aria-label="Open alerts preview"
      >
        <span className="text-lg leading-none" aria-hidden>
          🔔
        </span>
        {openCount > 0 ? (
          <span className="absolute -top-1 -right-1 min-w-[1.1rem] h-[1.1rem] px-1 rounded-full bg-amber-400 text-slate-900 text-[10px] font-bold flex items-center justify-center">
            {openCount > 99 ? '99+' : openCount}
          </span>
        ) : null}
      </button>
      {open ? (
        <div className="absolute right-0 top-full mt-2 w-[min(100vw-2rem,22rem)] rounded-xl border border-slate-700 bg-slate-900 shadow-2xl z-50 overflow-hidden">
          <div className="px-3 py-2 border-b border-slate-700 flex items-center justify-between">
            <span className="text-xs font-bold text-white">Critical alerts</span>
            <Link
              to={{ pathname: '/', hash: 'critical-alerts' }}
              className="text-[11px] font-semibold text-sky-400 hover:text-sky-300"
              onClick={() => setOpen(false)}
            >
              View on overview
            </Link>
          </div>
          <div className="max-h-80 overflow-y-auto p-2 space-y-2">
            {items.length === 0 ? (
              <p className="text-xs text-slate-400 px-2 py-4 text-center">No critical open alerts.</p>
            ) : (
              items.map((a) => (
                <div key={a.id} className="rounded-lg bg-slate-800/90 border border-slate-700/80 p-2.5 text-left">
                  <div className="flex flex-wrap items-center gap-1.5 mb-1">
                    <span className={`text-[9px] font-bold uppercase px-1.5 py-0.5 rounded ${severityClass(a.severity)}`}>
                      {(a.severity || 'info').toUpperCase()}
                    </span>
                    <span className="text-[9px] text-slate-500 uppercase">{a.alert_type}</span>
                    {a.lifecycle_status ? (
                      <span className="text-[9px] text-slate-400">· {a.lifecycle_status}</span>
                    ) : null}
                    <span className="text-[9px] text-slate-500 ml-auto tabular-nums">{relTime(a.created_at)}</span>
                  </div>
                  <p className="text-xs font-semibold text-white leading-snug line-clamp-2">{a.title}</p>
                  {(() => {
                    const snip = alertDescriptionSnippet(a)
                    return snip ? (
                      <p className="text-[10px] text-slate-400 mt-1 leading-snug line-clamp-2">{snip}</p>
                    ) : null
                  })()}
                  {a.supplier_id ? (
                    <p className="text-[10px] text-slate-500 mt-1 font-mono">{a.supplier_id}</p>
                  ) : null}
                </div>
              ))
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}
