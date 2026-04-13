import { useState } from 'react'

const SLIDES = [
  {
    title: 'Real-Time Monitoring',
    desc: 'Live feeds from yfinance, Finnhub, Open-Meteo, USGS, GDACS, and Google News — refreshed when you run analytics or fetch on demand.',
    accent: 'from-blue-500 to-cyan-400',
  },
  {
    title: '4-Dimensional Risk',
    desc: 'Operational, financial, geopolitical, and dependency risk — each scored 0–100 with transparent weights and thresholds.',
    accent: 'from-indigo-500 to-blue-500',
  },
  {
    title: 'Guided analytics',
    desc: 'Transparent scoring rules, exportable outputs, and a clear path to add narrative summaries on top of the numbers when your program is ready.',
    accent: 'from-violet-500 to-purple-600',
  },
  {
    title: 'Interactive Dashboards',
    desc: 'Geographic map, cascading filters, KPI breakdowns, and drill-down tables so stakeholders turn complex data into decisions.',
    accent: 'from-sky-500 to-blue-600',
  },
] as const

export default function SolutionCarousel() {
  const [i, setI] = useState(0)
  const n = SLIDES.length
  const prev = () => setI((x) => (x - 1 + n) % n)
  const next = () => setI((x) => (x + 1) % n)

  const s = SLIDES[i]

  return (
    <div className="relative">
      <button
        type="button"
        onClick={prev}
        className="absolute left-0 top-1/2 -translate-y-1/2 -translate-x-2 z-10 w-9 h-9 rounded-full bg-white/90 shadow-md border border-gray-200 text-blue-700 hover:bg-blue-50 flex items-center justify-center text-lg font-bold"
        aria-label="Previous"
      >
        ‹
      </button>
      <button
        type="button"
        onClick={next}
        className="absolute right-0 top-1/2 -translate-y-1/2 translate-x-2 z-10 w-9 h-9 rounded-full bg-white/90 shadow-md border border-gray-200 text-blue-700 hover:bg-blue-50 flex items-center justify-center text-lg font-bold"
        aria-label="Next"
      >
        ›
      </button>

      <div className="bg-white rounded-2xl shadow-xl border border-white/20 overflow-hidden mx-2">
        <div className={`h-36 bg-gradient-to-br ${s.accent} opacity-90`} />
        <div className="p-6 -mt-4 relative">
          <h3 className="text-lg font-bold text-[#0a1a3a]">{s.title}</h3>
          <p className="text-sm text-gray-600 mt-2 leading-relaxed">{s.desc}</p>
        </div>
        <div className="flex justify-center gap-2 pb-4">
          {SLIDES.map((_, idx) => (
            <button
              key={idx}
              type="button"
              onClick={() => setI(idx)}
              className={`h-2 rounded-full transition-all ${idx === i ? 'w-6 bg-blue-600' : 'w-2 bg-gray-300 hover:bg-gray-400'}`}
              aria-label={`Slide ${idx + 1}`}
            />
          ))}
        </div>
      </div>
    </div>
  )
}
