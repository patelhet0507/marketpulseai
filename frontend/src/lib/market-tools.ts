// Typed API layer for Market Signals and Scalper Mode.
// Both sections share the same backend market-data services; this module is
// the single place their endpoints and wire types are declared.

import { api, buildQuery } from "@/lib/api";

export type DataStatus = "live" | "delayed" | "cached" | "stale" | "unavailable";
export type Tone = "bull" | "bear" | "neutral" | "warn" | "info";

export interface SignalReason {
  key: string;
  text: string;
}

export interface SignalClassification {
  label: string;
  tone: Tone;
  confidence: "Low" | "Medium" | "High" | null;
  summary: string;
  reasons: SignalReason[];
  tags: string[];
  confirmations?: Record<string, number | boolean>;
  metrics?: Record<string, number | null>;
}

export interface SignalCard {
  instrument_id: string;
  ticker: string;
  name: string;
  exchange: string;
  sector?: string | null;
  ltp: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  prev_close?: number | null;
  pct_change: number | null;
  gap_pct?: number | null;
  volume: number | null;
  relative_volume: number | null;
  label: string;
  tone: Tone;
  confidence: "Low" | "Medium" | "High" | null;
  summary: string;
  reasons: SignalReason[];
  tags: string[];
  data_status: DataStatus;
  stale: boolean;
  observed_at: string | null;
  last_closed_candle_at?: string | null;
  error?: string | null;
}

export interface SignalFeedResponse {
  items: SignalCard[];
  total: number;
  limit: number;
  offset: number;
  universe_size: number;
  scanned: number;
  scan_limit: number;
  truncated: boolean;
  universe_meta: Record<string, unknown>;
  status_counts: Record<string, number>;
  market_status: MarketStatus;
  error: string | null;
  disclaimer: string;
}

export interface MarketStatus {
  state: string;
  is_open: boolean;
  is_trading_day: boolean;
  timezone: string;
  local_time: string;
  calendar_source: string;
  calendar_verified: boolean;
  session_start_local?: string;
  session_end_local?: string;
}

export interface SignalConfig {
  disclaimer: string;
  labels: { label: string; tone: Tone; explanation: string }[];
  indicator_guide: { key: string; name: string; simple: string }[];
  universes: {
    key: string;
    index_code: string;
    exchange: string;
    name: string;
    requires_dataset: boolean;
    dataset: { count: number; dataset_date: string | null; dataset_source: string | null } | null;
  }[];
  exchange_options: { value: string; label: string }[];
  timeframes: string[];
  data_statuses: Record<string, string>;
  constituents_note: string;
}

export interface SignalOverview {
  market_status: MarketStatus;
  sample_size: number;
  universe_size: number;
  exchange: string;
  breadth: {
    bullish: number;
    bearish: number;
    neutral: number;
    unavailable: number;
    bullish_pct: number | null;
    bearish_pct: number | null;
    by_label: Record<string, number>;
  };
  top_bullish: SignalCard[];
  top_bearish: SignalCard[];
  status_counts: Record<string, number>;
  error: string | null;
  note: string;
  disclaimer: string;
}

export interface SignalDetail {
  instrument_id: string;
  ticker: string;
  name: string;
  exchange: string;
  sector?: string | null;
  timeframe: string;
  signal: SignalClassification;
  snapshot: ScalperSnapshot;
  signal_history: { timestamp: string; close: number; label: string; tone: Tone; confidence: string | null }[];
  daily_bars: { timestamp: string; open: number; high: number; low: number; close: number; volume: number | null }[];
  indicator_guide: SignalConfig["indicator_guide"];
  disclaimer: string;
}

// ---------------- Scalper types ----------------

export interface QueryCondition {
  field: string;
  op: string;
  value: number | string | [number, number] | null;
  lookback?: number | null;
}

export interface QueryNode {
  op?: "AND" | "OR";
  conditions?: QueryCondition[];
  groups?: QueryNode[];
}

export interface ScalperConfig {
  disclaimer: string;
  fields: Record<string, string>;
  fundamental_fields: string[];
  technical_fields: string[];
  flag_fields: string[];
  fundamental_presets: { key: string; name: string; description: string; query: QueryNode }[];
  preset_strategies: { key: string; name: string; description: string; query: QueryNode }[];
  operators: string[];
  timeframes: string[];
  score_weights: Record<string, number>;
  angelone: { enabled: boolean; configured: boolean; historical_enabled: boolean; stream_enabled: boolean; market_data_only: boolean };
  data_statuses: Record<string, string>;
  fundamentals_note: string;
}

export interface ScoreComponent {
  name: string;
  weight: number;
  score: number | null;
  contribution: number | null;
  observation: string;
  reason: string;
}

export interface ScoreResult {
  score: number | null;
  label: string;
  stale: boolean;
  reason: string;
  weights: Record<string, number>;
  breakdown: ScoreComponent[];
}

export interface ScalperSnapshot {
  instrument_id?: string;
  ticker?: string;
  data_status: DataStatus;
  stale: boolean;
  observed_at: string | null;
  values: Record<string, number | null>;
  series?: Record<string, (number | null)[]>;
  candles?: { timestamp: string; open: number; high: number; low: number; close: number; volume: number | null }[];
  indicators?: Record<string, (number | null)[]>;
  error?: string | null;
  last_closed_candle_at?: string | null;
  [key: string]: unknown;
}

export interface ScreenRow {
  instrument_id: string;
  ticker: string;
  name: string;
  exchange: string;
  matched: boolean;
  data_status: DataStatus;
  stale: boolean;
  observed_at: string | null;
  values: Record<string, number | null>;
  fundamentals: Record<string, unknown>;
  conditions: { field: string; label: string; op: string; status: string; reason: string; observed?: unknown }[];
  score: ScoreResult;
  error?: string | null;
}

export interface ScreenResponse {
  total_universe: number;
  evaluated: number;
  matched_count: number;
  items: ScreenRow[];
  all_items: ScreenRow[];
  market_status: MarketStatus;
  error: string | null;
  disclaimer: string;
}

export interface SavedScreen {
  id: string;
  name: string;
  description: string | null;
  query: QueryNode;
  universe: string;
  timeframe: string;
  is_preset: boolean;
  created_at: string;
}

export interface ScalperAlert {
  id: string;
  name: string;
  kind: string;
  instrument_id: string | null;
  params: Record<string, unknown>;
  severity: "INFO" | "WARNING" | "CRITICAL";
  cooldown_minutes: number;
  enabled: boolean;
  last_triggered_at: string | null;
  last_observed_value: number | null;
  trigger_count: number;
}

export interface AlertEvent {
  id: string;
  alert_id: string;
  observed_value: number | null;
  observed_at: string;
  message: string;
  telegram_queued: boolean;
}

export interface WatchlistItem {
  id: string;
  instrument_id: string;
  pinned: boolean;
  note?: string | null;
  ticker?: string;
  name?: string;
  data_status?: DataStatus;
  values?: Record<string, number | null>;
  score?: ScoreResult;
}

export interface Watchlist {
  id: string;
  name: string;
  description?: string | null;
  is_default?: boolean;
  is_scalper?: boolean;
  created_at: string;
  items: WatchlistItem[];
}

// ---------------- API functions ----------------

export const signalsApi = {
  config: () => api.get<SignalConfig>("/signals/config"),
  overview: (exchange: string, sample = 25) =>
    api.get<SignalOverview>(`/signals/overview${buildQuery({ exchange, sample })}`),
  feed: (body: Record<string, unknown>) => api.post<SignalFeedResponse>("/signals/feed", body),
  detail: (instrumentId: string, timeframe = "5m") =>
    api.get<SignalDetail>(`/signals/stock/${instrumentId}${buildQuery({ timeframe })}`),
  constituentStatus: () => api.get<Record<string, unknown>[]>("/signals/constituents/status"),
  importConstituents: (body: Record<string, unknown>) =>
    api.post<Record<string, unknown>>("/signals/constituents/import", body),
};

export const scalperApi = {
  config: () => api.get<ScalperConfig>("/scalper/config"),
  overview: () => api.get<Record<string, unknown>>("/scalper/overview"),
  screen: (body: Record<string, unknown>) => api.post<ScreenResponse>("/scalper/screen", body),
  stock: (instrumentId: string, timeframe = "5m") =>
    api.get<Record<string, unknown>>(`/scalper/stock/${instrumentId}${buildQuery({ timeframe })}`),
  instruments: (q?: string, exchange?: string) =>
    api.get<{ id: string; ticker: string; name: string; exchange: string }[]>(
      `/scalper/instruments${buildQuery({ q, exchange, limit: 50 })}`,
    ),
  masterSearch: (q: string, exchange?: string) =>
    api.get<{ exchange: string; symbol: string; name: string; token: string; ticker: string }[]>(
      `/scalper/master/search${buildQuery({ q, exchange, limit: 25 })}`,
    ),
  resolve: (ticker: string, exchange: "NSE" | "BSE") =>
    api.post<{ id: string; ticker: string; name: string; exchange: string }>("/scalper/instruments/resolve", {
      ticker,
      exchange,
    }),
  listScreens: () => api.get<SavedScreen[]>("/scalper/screens"),
  createScreen: (body: Record<string, unknown>) => api.post<SavedScreen>("/scalper/screens", body),
  updateScreen: (id: string, body: Record<string, unknown>) =>
    api.patch<SavedScreen>(`/scalper/screens/${id}`, body),
  deleteScreen: (id: string) => api.delete<void>(`/scalper/screens/${id}`),
  listAlerts: () => api.get<ScalperAlert[]>("/scalper/alerts"),
  createAlert: (body: Record<string, unknown>) => api.post<ScalperAlert>("/scalper/alerts", body),
  updateAlert: (id: string, body: Record<string, unknown>) =>
    api.patch<ScalperAlert>(`/scalper/alerts/${id}`, body),
  deleteAlert: (id: string) => api.delete<void>(`/scalper/alerts/${id}`),
  alertEvents: (limit = 50) => api.get<AlertEvent[]>(`/scalper/alerts/events${buildQuery({ limit })}`),
  evaluateAlerts: (watchlistId?: string) =>
    api.post<Record<string, unknown>>(`/scalper/alerts/evaluate${buildQuery({ watchlist_id: watchlistId })}`),
  watchlists: () => api.get<Watchlist[]>("/scalper/watchlists"),
  fundamentals: (q?: string) =>
    api.get<Record<string, unknown>[]>(`/scalper/fundamentals${buildQuery({ q, limit: 100 })}`),
  importFundamentals: (body: Record<string, unknown>) =>
    api.post<Record<string, unknown>>("/scalper/fundamentals/import", body),
};

export const watchlistsApi = {
  list: () => api.get<Watchlist[]>("/watchlists"),
  create: (body: { name: string; description?: string; is_scalper?: boolean }) =>
    api.post<Watchlist>("/watchlists", body),
  remove: (id: string) => api.delete<void>(`/watchlists/${id}`),
  addItem: (id: string, body: { instrument_id: string; pinned?: boolean; note?: string }) =>
    api.post<WatchlistItem>(`/watchlists/${id}/items`, body),
  updateItem: (id: string, itemId: string, body: { pinned?: boolean; note?: string }) =>
    api.patch<WatchlistItem>(`/watchlists/${id}/items/${itemId}`, body),
  removeItem: (id: string, itemId: string) => api.delete<void>(`/watchlists/${id}/items/${itemId}`),
};

// ---------------- formatting helpers ----------------

export function formatPrice(value: number | null | undefined, currency = "₹"): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "N/A";
  return `${currency}${value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "N/A";
  return value.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function formatCompact(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "N/A";
  return value.toLocaleString("en-IN", { notation: "compact", maximumFractionDigits: 2 });
}

export function formatPct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "N/A";
  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}%`;
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("en-IN", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata",
  });
}
