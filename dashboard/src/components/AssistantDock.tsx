import { useEffect } from 'react'
import AssistantChatCore from './AssistantChatCore'

export default function AssistantDock({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  useEffect(() => {
    if (!open) return undefined
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  return (
    <>
      <button
        type="button"
        className="fixed inset-0 z-[60] bg-slate-900/20 backdrop-blur-[1px] lg:bg-slate-900/10"
        aria-label="Close assistant"
        onClick={onClose}
      />
      <div
        className="fixed bottom-0 left-0 right-0 z-[70] flex max-h-[85dvh] flex-col rounded-t-2xl border border-slate-200 bg-white shadow-[0_-8px_40px_rgba(15,23,42,0.15)] sm:bottom-6 sm:left-auto sm:right-6 sm:max-h-[min(640px,82vh)] sm:w-full sm:max-w-md sm:rounded-2xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="assistant-dock-title"
      >
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
          <div className="min-w-0">
            <h2 id="assistant-dock-title" className="text-sm font-bold text-slate-900">
              Assistant
            </h2>
            <p className="text-[10px] text-slate-500">Metrics &amp; methodology — docked window</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-lg leading-none text-slate-600 hover:bg-slate-50"
            aria-label="Close"
          >
            ×
          </button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden px-3 pb-3 pt-2">
          <AssistantChatCore compact />
        </div>
      </div>
    </>
  )
}
