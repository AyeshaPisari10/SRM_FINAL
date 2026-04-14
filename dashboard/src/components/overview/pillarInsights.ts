import {
  avgScore,
  levelDistribution,
  topCountriesByAvgOverall,
} from './insightDashboardUtils'
import type { SupplierRow } from '../../types/overview'

function kpiAvg(rows: SupplierRow[], key: string): number | null {
  const vals: number[] = []
  for (const r of rows) {
    const v = (r as Record<string, unknown>)[key]
    if (typeof v === 'number' && !Number.isNaN(v)) vals.push(v)
  }
  return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null
}

function kpiAvgFromGeoComponents(rows: SupplierRow[], key: string): number | null {
  const vals: number[] = []
  for (const r of rows) {
    const g = r.geo_components
    if (!g || typeof g !== 'object') continue
    const v = g[key]
    if (typeof v === 'number' && !Number.isNaN(v)) vals.push(v)
  }
  return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null
}

function worstSupplier(rows: SupplierRow[], scoreKey: keyof SupplierRow): { id: string; score: number } | null {
  let best: { id: string; score: number } | null = null
  for (const r of rows) {
    const v = r[scoreKey]
    if (typeof v === 'number' && !Number.isNaN(v)) {
      if (!best || v > best.score) best = { id: r.supplier_id, score: v }
    }
  }
  return best
}

export function narrativeGeo(rows: SupplierRow[]): string {
  if (!rows.length) return 'No supplier data available.'
  const avg = avgScore(rows, 'geopolitical_risk_score')
  const dist = levelDistribution(rows, 'geopolitical_risk_level')
  const top = topCountriesByAvgOverall(rows, 1)[0]
  const worst = worstSupplier(rows, 'geopolitical_risk_score' as keyof SupplierRow)

  const news = kpiAvgFromGeoComponents(rows, 'news_sentiment_risk')
  const disaster = kpiAvgFromGeoComponents(rows, 'disaster_alert_risk')
  const earthquake = kpiAvgFromGeoComponents(rows, 'earthquake_risk')
  const weather = kpiAvgFromGeoComponents(rows, 'weather_severity_risk')

  const parts: string[] = []
  if (avg != null) parts.push(`Avg geo risk: ${avg.toFixed(1)}/100.`)
  parts.push(`${dist.CRITICAL} CRITICAL, ${dist.HIGH} HIGH, ${dist.MEDIUM} MEDIUM, ${dist.LOW} LOW.`)
  if (top) parts.push(`Highest risk region: ${top.country} (${top.avg.toFixed(1)}).`)
  if (worst) parts.push(`Riskiest: ${worst.id} (${worst.score.toFixed(1)}).`)

  const kpis: string[] = []
  if (news != null) kpis.push(`War & conflict: ${news.toFixed(1)}`)
  if (disaster != null) kpis.push(`Disaster alerts: ${disaster.toFixed(1)}`)
  if (earthquake != null) kpis.push(`Earthquake: ${earthquake.toFixed(1)}`)
  if (weather != null) kpis.push(`Weather: ${weather.toFixed(1)}`)
  if (kpis.length) parts.push(`KPI avgs — ${kpis.join(', ')}.`)

  return parts.join(' ')
}

export function narrativePerformance(rows: SupplierRow[]): string {
  if (!rows.length) return 'No supplier data available.'
  const avg = avgScore(rows, 'performance_risk_score')
  const dist = levelDistribution(rows, 'performance_risk_level')
  const worst = worstSupplier(rows, 'performance_risk_score' as keyof SupplierRow)

  const delivery = kpiAvg(rows, 'delivery_risk')
  const quality = kpiAvg(rows, 'quality_risk')
  const fill = kpiAvg(rows, 'fill_rate_risk')
  const rejection = kpiAvg(rows, 'rejection_risk')

  const parts: string[] = []
  if (avg != null) parts.push(`Avg operational risk: ${avg.toFixed(1)}/100.`)
  parts.push(`${dist.CRITICAL} CRITICAL, ${dist.HIGH} HIGH across ${rows.length} suppliers.`)
  if (worst) parts.push(`Worst performer: ${worst.id} (${worst.score.toFixed(1)}).`)

  const kpis: string[] = []
  if (delivery != null) kpis.push(`Delivery delay: ${delivery.toFixed(1)}`)
  if (quality != null) kpis.push(`Quality: ${quality.toFixed(1)}`)
  if (fill != null) kpis.push(`Fill rate: ${fill.toFixed(1)}`)
  if (rejection != null) kpis.push(`Rejection: ${rejection.toFixed(1)}`)
  if (kpis.length) parts.push(`KPI avgs — ${kpis.join(', ')}.`)

  if (dist.CRITICAL > 0) parts.push(`${dist.CRITICAL} supplier(s) need immediate performance review.`)
  return parts.join(' ')
}

export function narrativeDependency(rows: SupplierRow[]): string {
  if (!rows.length) return 'No supplier data available.'
  const avg = avgScore(rows, 'dependency_risk_score')
  const dist = levelDistribution(rows, 'dependency_risk_level')
  const worst = worstSupplier(rows, 'dependency_risk_score' as keyof SupplierRow)

  const spend = kpiAvg(rows, 'spend_concentration_risk')
  const single = kpiAvg(rows, 'material_single_source_risk')
  const geoConc = kpiAvg(rows, 'geographic_concentration_risk')
  const vol = kpiAvg(rows, 'spend_volatility_risk')
  const lt = kpiAvg(rows, 'lead_time_risk')

  const parts: string[] = []
  if (avg != null) parts.push(`Avg dependency risk: ${avg.toFixed(1)}/100.`)
  parts.push(`${dist.CRITICAL} CRITICAL, ${dist.HIGH} HIGH.`)
  if (worst) parts.push(`Most concentrated: ${worst.id} (${worst.score.toFixed(1)}).`)

  const kpis: string[] = []
  if (spend != null) kpis.push(`Spend conc.: ${spend.toFixed(1)}`)
  if (single != null) kpis.push(`Single-source: ${single.toFixed(1)}`)
  if (geoConc != null) kpis.push(`Geo conc.: ${geoConc.toFixed(1)}`)
  if (vol != null) kpis.push(`Spend vol.: ${vol.toFixed(1)}`)
  if (lt != null) kpis.push(`Lead time: ${lt.toFixed(1)}`)
  if (kpis.length) parts.push(`KPI avgs — ${kpis.join(', ')}.`)

  return parts.join(' ')
}

export function narrativeFinancial(rows: SupplierRow[]): string {
  if (!rows.length) return 'No supplier data available.'
  const avg = avgScore(rows, 'financial_risk_score')
  const dist = levelDistribution(rows, 'financial_risk_level')
  const worst = worstSupplier(rows, 'financial_risk_score' as keyof SupplierRow)

  const debt = kpiAvg(rows, 'debt_risk')
  const liquidity = kpiAvg(rows, 'liquidity_risk')
  const profit = kpiAvg(rows, 'profitability_risk')
  const volatility = kpiAvg(rows, 'volatility_risk')
  const market = kpiAvg(rows, 'market_trend_risk')
  const news = kpiAvg(rows, 'news_sentiment_risk')

  const parts: string[] = []
  if (avg != null) parts.push(`Avg financial risk: ${avg.toFixed(1)}/100.`)
  parts.push(`${dist.CRITICAL} CRITICAL, ${dist.HIGH} HIGH.`)
  if (worst) parts.push(`Weakest: ${worst.id} (${worst.score.toFixed(1)}).`)

  const kpis: string[] = []
  if (debt != null) kpis.push(`Debt: ${debt.toFixed(1)}`)
  if (liquidity != null) kpis.push(`Liquidity: ${liquidity.toFixed(1)}`)
  if (profit != null) kpis.push(`Profitability: ${profit.toFixed(1)}`)
  if (volatility != null) kpis.push(`Volatility: ${volatility.toFixed(1)}`)
  if (market != null) kpis.push(`Market: ${market.toFixed(1)}`)
  if (news != null) kpis.push(`News: ${news.toFixed(1)}`)
  if (kpis.length) parts.push(`KPI avgs — ${kpis.join(', ')}.`)

  if (dist.CRITICAL > 0) parts.push(`Review ${dist.CRITICAL} CRITICAL supplier(s) for credit risk.`)
  return parts.join(' ')
}
