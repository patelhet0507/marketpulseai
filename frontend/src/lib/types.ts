// Types mirroring the FastAPI schemas. Keep in sync with backend/app/schemas.

export type DataMode = "live" | "demo" | "mixed";

export type Role = "SUPERADMIN" | "OWNER" | "ADMIN" | "RESEARCHER" | "VIEWER";

export interface UserProfile {
  id: string;
  email: string;
  display_name: string | null;
  role: Role;
  is_platform_owner?: boolean;
  is_active: boolean;
  is_verified: boolean;
  last_login_at?: string | null;
  password_changed_at?: string | null;
  deactivated_at?: string | null;
  created_at: string;
}

export interface AuthConfig {
  auth_required: boolean;
  registration_enabled: boolean;
  password_reset_enabled: boolean;
  password_min_length: number;
  cookie_auth_enabled: boolean;
  cookie_secure: boolean;
  access_token_ttl_seconds: number;
  roles: Role[];
}

export interface AuthSession {
  user: UserProfile;
  permissions: string[];
  csrf_token: string;
  access_token: string;
  expires_at: string;
  session_id: string;
  auth_method: string;
  message?: string;
}

export interface AuthState {
  user: UserProfile | null;
  permissions: string[];
  role: Role | null;
  session_id: string | null;
  auth_method: string | null;
  /** SEBI disclaimer acknowledgement for the current login session family. */
  disclaimer_acknowledged?: boolean;
  disclaimer_version?: string;
}

export interface DisclaimerStatus {
  acknowledged: boolean;
  required: boolean;
  disclaimer_version: string;
}

export interface UserSessionInfo {
  id: string;
  created_at: string;
  expires_at: string;
  ip_address?: string | null;
  user_agent?: string | null;
  revoked_at?: string | null;
  used_at?: string | null;
  is_current: boolean;
}

export type HealthState = "HEALTHY" | "DEGRADED" | "UNHEALTHY";

export interface ComponentHealth {
  name: string;
  state: HealthState;
  detail: string;
  checked_at: string;
  metrics: Record<string, unknown>;
}

export interface AlertRecord {
  id: string;
  dedup_key: string;
  code: string;
  severity: "warning" | "critical";
  status: "active" | "resolved";
  source: string;
  resource_id?: string | null;
  title: string;
  message: string;
  details: Record<string, unknown>;
  occurrence_count: number;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at?: string | null;
  delivered_externally: boolean;
}

export interface JobExecutionRecord {
  id: string;
  job_name: string;
  job_id?: string | null;
  job_type: string;
  provider?: string | null;
  resource_id?: string | null;
  host_id?: string | null;
  started_at: string;
  finished_at?: string | null;
  duration_ms?: number | null;
  status: string;
  retry_count: number;
  max_retries: number;
  next_retry_at?: string | null;
  error?: string | null;
  records_processed: number;
  records_rejected: number;
}

export interface ProviderOperationalSummary {
  source_id: string;
  key: string;
  name: string;
  enabled: boolean;
  availability: string;
  status: string;
  last_success_at?: string | null;
  consecutive_failures: number;
  rate_limited_24h: number;
  records_accepted_24h: number;
  records_rejected_24h: number;
}

export interface OperationsHealth {
  state: HealthState;
  timestamp: string;
  components: Record<string, ComponentHealth>;
  active_alerts: AlertRecord[];
  recent_jobs: JobExecutionRecord[];
  failed_jobs: JobExecutionRecord[];
  data_freshness: Record<string, unknown>;
  last_successful_ingestion?: string | null;
  provider_summary: Record<string, unknown> & { sources?: ProviderOperationalSummary[] };
  worker_availability: Record<string, unknown>;
  scheduler_status: Record<string, unknown>;
  note: string;
}

export interface EmailNotificationSettings {
  events: Record<string, boolean>;
  notifier_emails: string[];
  email_configured: boolean;
}

export interface PersonalApiKey {
  id: string;
  name: string;
  prefix: string | null;
  kind: string;
  scopes: string[];
  last_used_at?: string | null;
  last_used_ip?: string | null;
  expires_at?: string | null;
  revoked: boolean;
  revoked_at?: string | null;
  revoked_reason?: string | null;
  created_at: string;
  token?: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
  data_mode?: DataMode;
}

export interface HealthStatus {
  status: string;
  app: string;
  version: string;
  environment: string;
  database: string;
  timestamp: string;
  demo_mode: boolean;
}

export interface EventEntity {
  id: string;
  instrument_id: string;
  role: string;
  relevance: number;
  sentiment: string;
  confidence: number;
  mapping_class: string;
  evidence: Record<string, unknown>;
  review_status: string;
  ticker?: string | null;
  company_name?: string | null;
  exchange?: string | null;
}

export interface EventItem {
  id: string;
  headline: string;
  summary?: string | null;
  url?: string | null;
  source_id: string;
  source_name?: string | null;
  published_at: string;
  first_seen_at: string;
  event_category: string;
  country?: string | null;
  industries: string[];
  sentiment: string;
  novelty_score: number;
  evidence_quality: number;
  status: string;
  is_synthetic: boolean;
  cluster_id?: string | null;
  cluster_relation?: string | null;
  entities: EventEntity[];
  prediction_count: number;
  evaluation_status?: string | null;
  verification_status: "verified" | "unverified" | "demo";
  meta: Record<string, unknown>;
}

export interface Outcome {
  id: string;
  prediction_id: string;
  reference_price?: number | null;
  future_price?: number | null;
  benchmark_reference?: number | null;
  benchmark_future?: number | null;
  stock_return?: number | null;
  benchmark_return?: number | null;
  abnormal_return?: number | null;
  outcome_label: string;
  reference_at?: string | null;
  future_at?: string | null;
  evaluated_at: string;
  price_source: string;
  is_synthetic: boolean;
  horizon_days?: number | null;
  reference_bar_id?: string | null;
  future_bar_id?: string | null;
  benchmark_instrument_id?: string | null;
  benchmark_ticker?: string | null;
  benchmark_reference_bar_id?: string | null;
  benchmark_future_bar_id?: string | null;
  stock_price_method: string;
  benchmark_price_method?: string | null;
  benchmark_alignment?: string | null;
  outcome_available_at?: string | null;
}

export interface Prediction {
  id: string;
  event_id: string;
  instrument_id: string;
  model_id: string;
  model_name?: string | null;
  model_version?: string | null;
  horizon_days: number;
  direction: string;
  impact_category: string;
  sentiment: string;
  p_bullish: number;
  p_bearish: number;
  p_neutral: number;
  expected_abnormal_return?: number | null;
  confidence: number;
  is_calibrated: boolean;
  evidence_quality: number;
  novelty: number;
  explanation?: string | null;
  risk_factors: string[];
  missing_information: string[];
  source_urls: string[];
  features: Record<string, unknown>;
  data_snapshot: Record<string, unknown>;
  status: string;
  predicted_at: string;
  outcome_available_at?: string | null;
  expires_at?: string | null;
  expired_at?: string | null;
  expiry_reason?: string | null;
  invalidated_at?: string | null;
  invalidation_reason?: string | null;
  is_synthetic: boolean;
  ticker?: string | null;
  company_name?: string | null;
  exchange?: string | null;
  headline?: string | null;
  outcome?: Outcome | null;
}

export interface EventEntityMention {
  id: string;
  mention_text: string;
  mention_type: string;
  resolved_instrument_id?: string | null;
  confidence: number;
  resolution_state: string;
  evidence: Record<string, unknown>;
  review_status: string;
}

export interface EventClusterSummary {
  id: string;
  canonical_event_id?: string | null;
  title: string;
  event_category: string;
  first_published_at: string;
  last_published_at: string;
  source_count: number;
  member_count: number;
  status: string;
}

export interface EventClusterDetail {
  cluster: EventClusterSummary | null;
  relation: string | null;
  members: EventItem[];
}

export interface EventDetail extends EventItem {
  original_timezone?: string | null;
  published_at_original?: string | null;
  dedup_group: string;
  raw_document_status?: string | null;
  provenance: Record<string, unknown>;
  entity_mentions: EventEntityMention[];
  cluster: EventClusterSummary | null;
  related_events: EventItem[];
  predictions: Prediction[];
}

export interface PredictionRunReport {
  created: Prediction[];
  skipped: Array<Record<string, unknown>>;
  errors: string[];
}

export interface EventList {
  items: EventItem[];
  total: number;
  limit: number;
  offset: number;
  data_mode: DataMode;
}

export interface Exchange {
  id: string;
  code: string;
  name: string;
  country: string;
  timezone: string;
  currency: string;
  is_active: boolean;
  capabilities: Record<string, unknown>;
}

export interface Instrument {
  id: string;
  ticker: string;
  name: string;
  exchange_id: string;
  exchange_code?: string | null;
  timezone?: string | null;
  isin?: string | null;
  sector?: string | null;
  industry?: string | null;
  country?: string | null;
  currency?: string | null;
  aliases: string[];
  is_active: boolean;
  status: string;
  asset_type: string;
  provider_symbols: Record<string, string>;
  parent_instrument_id?: string | null;
  meta: Record<string, unknown>;
}

export interface PriceBar {
  id: string;
  instrument_id: string;
  interval: string;
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  adj_close?: number | null;
  volume?: number | null;
  currency?: string | null;
  source: string;
  is_synthetic: boolean;
}

export interface PriceSeries {
  instrument_id: string;
  ticker: string;
  interval: string;
  bars: PriceBar[];
  data_mode: DataMode;
}

export interface ImportReport {
  kind: string;
  preview: boolean;
  rows: number;
  imported: number;
  updated: number;
  skipped: number;
  conflicts: number;
  errors: string[];
  warnings: string[];
  imported_ids: string[];
  by_asset_type: Record<string, number>;
  by_status: Record<string, number>;
}

export interface PriceDataIssue {
  id: string;
  instrument_id: string;
  source: string;
  provider_timestamp?: string | null;
  issue_code: string;
  severity: string;
  reason: string;
  row_data: Record<string, unknown>;
  resolved: boolean;
  resolved_at?: string | null;
  resolution_note?: string | null;
  created_at: string;
}

export interface InstrumentQuality {
  instrument_id: string;
  ticker: string;
  exchange: string;
  bars: number;
  first_bar_at?: string | null;
  last_bar_at?: string | null;
  freshness_seconds?: number | null;
  stale: boolean;
  synthetic_bars: number;
  suspect_bars: number;
  sources: Record<string, number>;
  open_issues: number;
  missing_business_days: number;
  calendar_basis: string;
  calendar_fully_verified: boolean;
  currencies: string[];
  adjustment_methods: string[];
}

export interface ExchangeCoverage {
  exchange_id: string;
  code: string;
  name: string;
  country: string;
  timezone: string;
  currency: string;
  registry_status: string;
  capability_notes: string;
  prices_capability: string;
  active_instruments: number;
  real_instruments_with_prices: number;
  missing_real_price_data: number;
  stale_real_instruments: number;
  demo_instruments_with_prices: number;
  latest_real_price_at?: string | null;
  latest_demo_price_at?: string | null;
  provider_mix: Record<string, number>;
}

export interface PriceProviderStatus {
  key: string;
  display_name: string;
  state: string;
  realtime: boolean;
  delayed: boolean;
  historical: boolean;
  corporate_actions: boolean;
  restricted: boolean;
  access_type: string;
  licensing_note: string;
  rate_limit_per_minute?: number | null;
  rate_limit_note: string;
  freshness_note: string;
  supported_exchanges: string[];
  supported_asset_types: string[];
  last_status?: string | null;
  last_attempt_at?: string | null;
  last_success_at?: string | null;
  last_error?: string | null;
  notes: string;
}

export interface MarketCoverage {
  generated_at: string;
  stale_after_days: number;
  exchanges: ExchangeCoverage[];
  price_providers: PriceProviderStatus[];
  note: string;
}

export interface MarketCalendarRecord {
  exchange_code: string;
  calendar_date: string;
  is_trading_day: boolean;
  open_time?: string | null;
  close_time?: string | null;
  is_early_close: boolean;
  holiday_name?: string | null;
  note?: string | null;
  calendar_source: string;
}

export interface MarketSession {
  exchange_code: string;
  session_date: string;
  timezone: string;
  is_trading_day: boolean;
  open_local?: string | null;
  close_local?: string | null;
  open_utc?: string | null;
  close_utc?: string | null;
  is_early_close: boolean;
  calendar_source: string;
  is_explicit: boolean;
  calendar_fully_verified: boolean;
}

export interface TelegramPreference {
  enabled: boolean;
  paused: boolean;
  categories: Record<string, boolean>;
  min_price_move_pct: number;
  minimum_priority: string;
  quiet_hours_start?: string | null;
  quiet_hours_end?: string | null;
  timezone: string;
  digest_frequency: string;
  cooldown_minutes: number;
}

export interface TelegramStatus {
  configured: boolean;
  mode: string;
  shared_bot?: boolean;
  bot_username?: string | null;
  personal_bot_configured?: boolean;
  using_platform_bot?: boolean;
  identity_verified?: boolean;
  verified_telegram_id_masked?: string | null;
  membership_status?: string | null;
  linked: boolean;
  username?: string | null;
  linked_at?: string | null;
  last_seen_at?: string | null;
  preferences: TelegramPreference | null;
  note: string;
}

export interface TelegramLinkCode {
  code: string;
  expires_at: string;
  note: string;
}

export interface TelegramDelivery {
  id: string;
  category: string;
  priority: string;
  title: string;
  body: string;
  status: string;
  attempts: number;
  last_error?: string | null;
  scheduled_for: string;
  sent_at?: string | null;
  created_at: string;
}

export interface TelegramTestResult {
  queued: boolean;
  detail: string;
  delivery_id?: string | null;
}

export interface MarketDataQualitySummary {
  generated_at: string;
  stale_after_days: number;
  instruments_total: number;
  instruments_with_data: number;
  instruments_no_data: number;
  instruments_stale: number;
  total_bars: number;
  suspect_bars: number;
  synthetic_bars: number;
  open_issues: number;
  latest_bar_at?: string | null;
  provider_mix: Record<string, number>;
  instruments: InstrumentQuality[];
}

export interface ReviewQueueItem {
  item_type: string;
  item_id: string;
  title: string;
  subtitle?: string | null;
  reason: string;
  confidence?: number | null;
  mapping_class?: string | null;
  event_id?: string | null;
  instrument_id?: string | null;
  current_value: Record<string, unknown>;
  latest_action?: ReviewAction | null;
}

export interface ReviewAction {
  id: string;
  item_type: string;
  item_id: string;
  decision: string;
  original_value: Record<string, unknown>;
  corrected_value: Record<string, unknown>;
  reason: string;
  reviewer: string;
  created_at: string;
}

export interface PriceFetchResult {
  instrument_id: string;
  ticker: string;
  stored: number;
  provider: string;
  capabilities: Record<string, unknown>;
  data_mode: DataMode;
}

export interface MarketIndex {
  code: string;
  name: string;
  country: string;
  last?: number | null;
  change_pct?: number | null;
  as_of?: string | null;
  source: string;
  is_synthetic: boolean;
}

export interface StockIntelligence {
  instrument: Instrument;
  latest_price?: PriceBar | null;
  price_change_5d?: number | null;
  volatility_20d_annualized?: number | null;
  events: EventItem[];
  predictions: Prediction[];
  watchlist_ids: string[];
  source_mix: Record<string, number>;
  data_mode: DataMode;
  notes: string[];
}

export interface Source {
  id: string;
  key: string;
  name: string;
  category: string;
  country?: string | null;
  website_url?: string | null;
  connector: string;
  auth_type: string;
  polling_interval_seconds: number;
  rate_limit: Record<string, unknown>;
  reliability_level: string;
  enabled: boolean;
  capabilities: Record<string, unknown>;
  last_success_at?: string | null;
  last_error_at?: string | null;
  last_error?: string | null;
  config: Record<string, unknown>;
}

export interface SourceHealth {
  source_id: string;
  key: string;
  name: string;
  category: string;
  connector: string;
  enabled: boolean;
  availability: "AVAILABLE" | "NOT_CONFIGURED" | "RESTRICTED" | "UNAVAILABLE" | "DISABLED";
  availability_reason: string;
  status:
    | "healthy"
    | "degraded"
    | "failing"
    | "rate_limited"
    | "backoff"
    | "stale"
    | "unconfigured"
    | "disabled";
  last_attempt_at?: string | null;
  last_success_at?: string | null;
  last_error_at?: string | null;
  last_error?: string | null;
  last_http_status?: number | null;
  last_outcome?: string | null;
  consecutive_failures: number;
  backoff_until?: string | null;
  documents_ingested_24h: number;
  records_received_24h: number;
  records_accepted_24h: number;
  records_rejected_24h: number;
  duplicates_24h: number;
  errors_24h: number;
  rate_limited_24h: number;
  average_delay_seconds?: number | null;
  freshness_seconds?: number | null;
  capabilities: Record<string, unknown>;
}

export interface ConnectorHealthSummary {
  active_connectors: number;
  failed_connectors: number;
  disabled_connectors: number;
  rate_limited_connectors: number;
  backoff_connectors: number;
  sources_available: number;
  sources_not_configured: number;
  sources_restricted: number;
  sources_unavailable: number;
  last_collection_at?: string | null;
  documents_24h: number;
  records_received_24h: number;
  records_accepted_24h: number;
  records_rejected_24h: number;
  duplicates_24h: number;
  rate_limit_errors_24h: number;
  auth_errors_24h: number;
  data_delay_notes: string[];
  sources: SourceHealth[];
  data_mode: DataMode;
}

export interface IngestResult {
  started_at: string;
  finished_at: string;
  runs: SourceRun[];
  documents_ingested: number;
  events_created: number;
  errors: string[];
  data_mode: DataMode;
}

export interface SourceRun {
  id: string;
  source_id: string;
  started_at: string;
  finished_at?: string | null;
  status: string;
  outcome?: string | null;
  http_status?: number | null;
  rate_limited: boolean;
  records_received: number;
  records_accepted: number;
  records_rejected: number;
  freshness_seconds?: number | null;
  duration_ms?: number | null;
  documents_found: number;
  documents_ingested: number;
  duplicates: number;
  invalid: number;
  errors: number;
  error_message?: string | null;
  stats: Record<string, unknown>;
}

export interface LeaderboardRow {
  model_id: string;
  model_name: string;
  model_version: string;
  horizon_days?: number | null;
  predictions: number;
  evaluated: number;
  pending: number;
  accuracy?: number | null;
  balanced_accuracy?: number | null;
  precision?: number | null;
  recall?: number | null;
  f1?: number | null;
  brier_score?: number | null;
  calibration_error?: number | null;
  mae_abnormal_return?: number | null;
  synthetic_evaluated: number;
  note?: string | null;
}

export interface AccuracySummary {
  models: LeaderboardRow[];
  by_market: Record<string, Record<string, unknown>>;
  by_event_category: Record<string, Record<string, unknown>>;
  by_horizon: Record<string, Record<string, unknown>>;
  evaluated_total: number;
  pending_total: number;
  data_mode: string;
  disclaimer: string;
}

export interface Worker {
  worker_id: string;
  name?: string | null;
  last_seen_at: string;
  current_job_id?: string | null;
  current_model?: string | null;
  jobs_completed: number;
  jobs_failed: number;
  last_prediction_at?: string | null;
  is_online: boolean;
  meta: Record<string, unknown>;
}

export interface Experiment {
  id: string;
  name: string;
  model_id?: string | null;
  dataset_id?: string | null;
  status: string;
  notebook?: string | null;
  params: Record<string, unknown>;
  metrics: Record<string, unknown>;
  artifacts: Record<string, unknown>;
  notes?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  created_at: string;
  dataset_version?: string | null;
  dataset_start?: string | null;
  dataset_end?: string | null;
  feature_config: Record<string, unknown>;
  target_definition?: string | null;
  horizon_days?: number | null;
  split_methodology?: string | null;
  embargo_config: Record<string, unknown>;
  sample_sizes: Record<string, unknown>;
  runtime_environment: Record<string, unknown>;
  protocol_version?: string | null;
}

export interface CalibrationBin {
  bin: string;
  count: number;
  avg_confidence: number;
  accuracy: number;
}

export interface DirectionMetrics {
  status: string;
  n: number;
  evaluable: number;
  abstentions: number;
  coverage?: number | null;
  accuracy?: number | null;
  accuracy_conservative?: number | null;
  balanced_accuracy?: number | null;
  precision?: number | null;
  recall?: number | null;
  f1?: number | null;
  roc_auc?: number | null;
  pr_auc?: number | null;
  brier_score?: number | null;
  calibration_error?: number | null;
  confusion?: { labels: string[]; matrix: number[][] } | null;
  calibration_bins: CalibrationBin[];
}

export interface ReturnMetrics {
  status: string;
  n: number;
  mae?: number | null;
  rmse?: number | null;
  mean_abnormal_return?: number | null;
  median_abnormal_return?: number | null;
  error_quantiles: Record<string, number>;
  absolute_error_quantiles: Record<string, number>;
}

export interface OperationalMetrics {
  evaluated_predictions: number;
  awaiting_outcomes: number;
  expired: number;
  invalidated: number;
  excluded_synthetic: number;
  exclusion_reasons: Record<string, number>;
  false_positive_rate?: number | null;
  false_positive_n: number;
  false_negative_rate?: number | null;
  false_negative_n: number;
  high_impact_precision?: number | null;
  high_impact_n: number;
}

export interface EvaluationWindow {
  event_start?: string | null;
  event_end?: string | null;
  evaluated_start?: string | null;
  evaluated_end?: string | null;
}

export interface ModelEvaluation {
  model_id: string;
  model_name: string;
  model_version: string;
  horizon_days: number;
  status: string;
  direction: DirectionMetrics;
  returns: ReturnMetrics;
  operational: OperationalMetrics;
  window: EvaluationWindow;
  notes: string[];
}

export interface BreakdownRow {
  group: string;
  n: number;
  status: string;
  accuracy?: number | null;
  balanced_accuracy?: number | null;
  brier_score?: number | null;
}

export interface DatasetCoverage {
  instruments_total: number;
  instruments_with_prices: number;
  benchmark_instruments: string[];
  horizons_with_outcomes: number[];
  predictions_total: number;
  predictions_evaluated: number;
  predictions_waiting: number;
  predictions_expired: number;
  predictions_invalidated: number;
  synthetic_predictions: number;
  min_samples: number;
}

export interface ResearchEvaluation {
  generated_at: string;
  data_mode: string;
  min_samples: number;
  models: ModelEvaluation[];
  by_market: BreakdownRow[];
  by_sector: BreakdownRow[];
  by_event_category: BreakdownRow[];
  by_horizon: BreakdownRow[];
  status_summary: Record<string, number>;
  coverage: DatasetCoverage;
  window: EvaluationWindow;
  notes: string[];
  disclaimer: string;
}

export interface LifecycleSummary {
  total: number;
  by_status: Record<string, number>;
  predicted: number;
  waiting: number;
  outcome_available: number;
  evaluated: number;
  expired: number;
  invalidated: number;
  earliest_predicted_at?: string | null;
  latest_predicted_at?: string | null;
  notes: string[];
}

export interface MaturityStats {
  examined: number;
  waiting: number;
  outcome_available: number;
  expired: number;
  skipped: number;
  reasons: Record<string, number>;
  generated_at: string;
}

export interface ComparisonRow {
  model_id?: string | null;
  model_name: string;
  model_version: string;
  role: "MODEL" | "REFERENCE";
  availability: "AVAILABLE" | "NOT_AVAILABLE";
  availability_reason?: string | null;
  predictions: number;
  evaluated: number;
  common_evaluated: number;
  accuracy_common?: number | null;
  balanced_accuracy_common?: number | null;
  brier_common?: number | null;
  horizons: number[];
  status: string;
  note?: string | null;
}

export interface ModelComparison {
  generated_at: string;
  horizon_days?: number | null;
  common_keys: number;
  populations_identical: boolean;
  rows: ComparisonRow[];
  disclaimer: string;
}

export interface ColabStatus {
  connected: boolean;
  workers: Worker[];
  pending_jobs: number;
  running_jobs: number;
  completed_jobs: number;
  failed_jobs: number;
  last_heartbeat?: string | null;
  last_prediction_at?: string | null;
  active_experiment?: Experiment | null;
  current_model?: string | null;
}

export interface MLJob {
  id: string;
  kind: string;
  status: string;
  payload: Record<string, unknown>;
  result?: Record<string, unknown> | null;
  claimed_by?: string | null;
  claimed_at?: string | null;
  lease_expires_at?: string | null;
  attempts: number;
  error?: string | null;
  created_at: string;
  completed_at?: string | null;
}

export interface ModelRecord {
  id: string;
  name: string;
  version: string;
  kind: string;
  provider: string;
  description?: string | null;
  weights_uri?: string | null;
  weights_license?: string | null;
  training_dataset_license?: string | null;
  config: Record<string, unknown>;
  metrics: Record<string, unknown>;
  is_active: boolean;
  created_at: string;
}

export interface AdapterDescriptor {
  key: string;
  display_name: string;
  version: string;
  kind: string;
  requires: string[];
  available: boolean;
  availability_reason: string;
}

export interface MetricsSummary {
  by_model: Array<Record<string, unknown>>;
  by_horizon: Record<string, Record<string, unknown>>;
  evaluated_predictions: number;
  pending_predictions: number;
  synthetic_evaluations: number;
  generated_at: string;
  disclaimer: string;
}

export interface WatchlistItem {
  id: string;
  watchlist_id: string;
  instrument_id: string;
  note?: string | null;
  ticker?: string | null;
  company_name?: string | null;
  exchange?: string | null;
  country?: string | null;
  sector?: string | null;
  latest_price?: number | null;
  price_currency?: string | null;
  price_at?: string | null;
  price_age_hours?: number | null;
  price_is_stale?: boolean | null;
  price_source?: string | null;
  price_is_synthetic: boolean;
  recent_events: EventItem[];
  recent_predictions: Prediction[];
}

export interface Watchlist {
  id: string;
  name: string;
  description?: string | null;
  is_default: boolean;
  items: WatchlistItem[];
  created_at: string;
}

export interface NotificationItem {
  id: string;
  event_id?: string | null;
  prediction_id?: string | null;
  title: string;
  body: string;
  priority: string;
  channel: string;
  status: string;
  sent_at?: string | null;
  read_at?: string | null;
  meta: Record<string, unknown>;
  created_at: string;
}

export interface PushDevice {
  id: string;
  platform: string;
  device_label?: string | null;
  registered_at?: string | null;
}

export interface NotificationThresholds {
  min_priority: string;
  min_confidence: number;
  min_impact: string;
  notify_on_model_disagreement: boolean;
  notify_on_watchlist_events: boolean;
  notify_on_high_relevance: boolean;
  notify_on_verified_high_impact: boolean;
  notify_on_new_predictions: boolean;
  notify_on_prediction_outcomes: boolean;
  notify_on_provider_warnings: boolean;
  notify_on_data_quality_warnings: boolean;
  notify_demo_events: boolean;
  quiet_hours_start?: string | null;
  quiet_hours_end?: string | null;
  timezone: string;
  push_enabled: boolean;
}

export interface Setting {
  key: string;
  value: Record<string, unknown>;
}

export interface AuditLog {
  id: string;
  actor: string;
  action: string;
  entity_type?: string | null;
  entity_id?: string | null;
  detail: Record<string, unknown>;
  ip_address?: string | null;
  created_at: string;
}

export interface BacktestMetrics {
  n: number;
  accuracy?: number | null;
  balanced_accuracy?: number | null;
  precision?: number | null;
  recall?: number | null;
  f1?: number | null;
  roc_auc?: number | null;
  pr_auc?: number | null;
  brier_score?: number | null;
  calibration_error?: number | null;
  mae_abnormal_return?: number | null;
  false_positives_per_day?: number | null;
}

export interface BacktestResponse {
  run_id: string;
  horizon_days: number;
  split: {
    train: number;
    validation: number;
    test: number;
    train_end?: string | null;
    validation_end?: string | null;
    embargo_days: number;
    duplicate_events_across_splits: number;
  };
  models: Array<{
    model_id: string;
    model_name: string;
    model_version: string;
    metrics: BacktestMetrics;
    baselines: Record<string, BacktestMetrics>;
    calibration_bins: Array<Record<string, unknown>>;
    notes: string[];
  }>;
  events_total: number;
  events_evaluated: number;
  created_at: string;
  data_mode: string;
  disclaimer: string;
}

export interface Overview {
  generated_at: string;
  data_mode: DataMode;
  indices: MarketIndex[];
  important_events: EventItem[];
  direction_counts: Record<string, number>;
  high_impact_predictions: Prediction[];
  top_affected_stocks: Array<{
    instrument_id: string;
    ticker: string;
    company_name: string;
    exchange: string;
    prediction_count: number;
    latest_direction: string;
    max_impact: string;
  }>;
  latest_source_updates: Array<{
    source_id: string;
    name: string;
    category: string;
    last_success_at?: string | null;
    last_error?: string | null;
  }>;
  model_performance: LeaderboardRow[];
  active_models: Array<{
    model_id: string;
    name: string;
    version: string;
    kind: string;
    adapter_key?: string | null;
    available: boolean;
    availability_reason?: string | null;
  }>;
  colab: ColabStatus;
  data_quality: DataQuality;
  counts: Record<string, number>;
  warnings: string[];
}

export interface StatusCount {
  label: string;
  count: number;
}

export interface DataQuality {
  real_events: number;
  demo_events: number;
  verified_mappings: number;
  unverified_mappings: number;
  instruments_total: number;
  instruments_with_prices: number;
  instrument_coverage_pct?: number | null;
  fresh_instruments: number;
  stale_instruments: number;
  no_price_instruments: number;
  latest_price_at?: string | null;
  provider_health: Record<string, number>;
  failed_ingestions_24h: number;
  latest_successful_ingestion?: string | null;
  delayed_sources: number;
  unavailable_sources: number;
  restricted_sources: number;
  not_configured_sources: number;
  statuses: StatusCount[];
}
