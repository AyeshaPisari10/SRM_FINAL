/** Rows from GET /api/alerts */
export interface AlertRecord {
  id: number
  public_id: string
  supplier_id: string | null
  alert_type: string
  severity: string | null
  title: string
  body: string
  status: string
  risk_context_json: string | null
  created_at: string
  resolved_at: string | null
  lifecycle_status?: string
  assignee?: string | null
  correlation_id?: string | null
  /** True when row is derived from portfolio CRITICAL (no DB alert yet). */
  synthetic?: boolean
  /** Present when listing with include_priority=1 */
  priority_score?: number | null
  priority_risk_score?: number | null
  priority_trend_factor?: number | null
  trend_direction?: string | null
}

export interface RecommendationBlock {
  summary: string
  recommendations: string[]
  business_impact: string
  monitoring_suggestions: string[]
}

export interface CriticBlock {
  confidence_score: number
  issues: string[]
  verdict: string
}

export interface AiAnalyzeResponse {
  supplier_id?: string
  mode?: string
  context?: Record<string, unknown>
  recommendation?: RecommendationBlock
  critic?: CriticBlock | null
  human_review_required?: boolean
  run?: { id: number; public_id: string; created_at: string }
  error?: string
}

export interface AiStatusResponse {
  azure_openai_configured: boolean
  deployment: string
  embeddings_configured?: boolean
  embedding_deployment?: string
  rag_chunks?: number
}

export interface AiSuggestedApi {
  method: string
  path: string
  body: Record<string, unknown>
}

export interface AiIntentResponse {
  intent: string
  supplier_id: string | null
  confidence: number
  suggested_api: AiSuggestedApi | null
  source: string
}

export interface MethodologyQaResponse {
  answer: string
  topics: string[]
  error?: string
  rag_citations?: { source: string; chunk_key: string; score: number }[]
}

export interface AiRunRecord {
  id: number
  public_id: string
  supplier_id: string | null
  created_at: string
  context_json: string | null
  recommendation_json: string | null
  critic_json: string | null
  confidence_score: number | null
  verdict: string | null
}

export interface AutoScanResponse {
  skipped?: boolean
  reason?: string
  created: unknown[]
  evaluated?: number
  dry_run?: boolean
}

export interface PortfolioSummaryBlock {
  executive_summary?: string
  key_themes?: string[]
  suggested_focus?: string[]
  data_gaps?: string[]
}

export interface PortfolioSummaryResponse {
  summary?: PortfolioSummaryBlock
  facts?: Record<string, unknown>
  correlation_id?: string
  error?: string
}
