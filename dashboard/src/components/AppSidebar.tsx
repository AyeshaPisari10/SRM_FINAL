import { NavLink } from 'react-router-dom'

const linkBase =
  'flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition-colors'
const inactive = 'text-slate-300 hover:bg-white/[0.06] hover:text-white'
const active = 'bg-[#1e3a5f] text-white shadow-inner border border-sky-500/25'

const riskLinkBase =
  'flex items-center gap-3 pl-3 pr-3 py-2 rounded-xl text-[13px] font-medium transition-colors'
const riskInactive = 'text-slate-400 hover:bg-white/[0.06] hover:text-white'
const riskActive = 'bg-white/[0.08] text-white border border-white/10'

export default function AppSidebar({
  mobileOpen = false,
  onClose,
  onOpenAssistant,
}: {
  openAlertCount?: number
  mobileOpen?: boolean
  onClose?: () => void
  onOpenAssistant?: () => void
}) {
  const close = () => onClose?.()

  return (
    <aside
      className={[
        'z-40 flex w-[min(18rem,88vw)] max-w-72 shrink-0 flex-col bg-[#0b1220] text-white',
        'border-r border-slate-900/80',
        'fixed inset-y-0 left-0 h-[100dvh] min-h-0 lg:static lg:h-auto lg:max-w-none lg:w-[260px] lg:translate-x-0',
        'transition-transform duration-200 ease-out motion-reduce:transition-none',
        mobileOpen ? 'translate-x-0 shadow-2xl' : '-translate-x-full lg:translate-x-0',
      ].join(' ')}
    >
      <div className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-5">
        <div className="flex min-w-0 flex-col gap-1">
          <img
            src="/ntt-data-logo.svg"
            alt="NTT DATA"
            className="h-9 w-auto max-w-[200px] object-contain object-left"
          />
          <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-slate-500 pl-0.5">Supplier intelligence</p>
        </div>
        <button
          type="button"
          className="rounded-lg p-2 text-slate-400 hover:bg-white/10 hover:text-white lg:hidden"
          aria-label="Close menu"
          onClick={close}
        >
          <span className="text-xl leading-none" aria-hidden>
            ×
          </span>
        </button>
      </div>
      <nav
        id="app-sidebar-nav"
        className="flex-1 space-y-1 overflow-y-auto overflow-x-hidden px-3 py-4 overscroll-contain"
      >
        <NavLink to="/" end onClick={close} className={({ isActive }) => `${linkBase} ${isActive ? active : inactive}`}>
          <span className="flex-1">Overview</span>
        </NavLink>
        <NavLink
          to="/analysis?pillar=overall"
          onClick={close}
          className={({ isActive }) => `${riskLinkBase} ${isActive ? riskActive : riskInactive}`}
        >
          Overall risk
        </NavLink>

        <div className="px-1 pb-1 pt-5 text-[10px] font-bold uppercase tracking-[0.2em] text-slate-600">Risk categories</div>
        <NavLink
          to="/analysis?pillar=geopolitical"
          onClick={close}
          className={({ isActive }) => `${riskLinkBase} ${isActive ? riskActive : riskInactive}`}
        >
          Geopolitical
        </NavLink>
        <NavLink
          to="/analysis?pillar=operational"
          onClick={close}
          className={({ isActive }) => `${riskLinkBase} ${isActive ? riskActive : riskInactive}`}
        >
          Operational
        </NavLink>
        <NavLink
          to="/analysis?pillar=dependency"
          onClick={close}
          className={({ isActive }) => `${riskLinkBase} ${isActive ? riskActive : riskInactive}`}
        >
          Dependency
        </NavLink>
        <NavLink
          to="/analysis?pillar=financial"
          onClick={close}
          className={({ isActive }) => `${riskLinkBase} ${isActive ? riskActive : riskInactive}`}
        >
          Financial
        </NavLink>

        <div className="px-1 pb-1 pt-5 text-[10px] font-bold uppercase tracking-[0.2em] text-slate-600">Workspace</div>
        <button
          type="button"
          onClick={() => {
            close()
            onOpenAssistant?.()
          }}
          className={`${linkBase} ${inactive} w-full text-left`}
        >
          <span className="flex-1">Assistant</span>
        </button>
      </nav>
      <div className="mt-auto border-t border-white/[0.06] px-4 py-4">
        <p className="text-[10px] leading-relaxed text-slate-500">Powered by AI &amp; Real-time Global Data</p>
      </div>
    </aside>
  )
}
