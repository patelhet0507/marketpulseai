import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/feedback/toast";
import { ConfirmProvider } from "@/components/feedback/modal";
import SignalsPage from "@/pages/signals-page";
import ScalperPage from "@/pages/scalper-page";

vi.mock("@/lib/auth", () => ({
  useAuth: () => ({ hasPermission: () => true, user: { id: "u1" }, permissions: ["settings:manage"] }),
}));

vi.mock("@/lib/market-tools", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/market-tools")>();

  const signalCard = {
    instrument_id: "i1",
    ticker: "RELIANCE",
    name: "Reliance Industries Ltd",
    exchange: "NSE",
    sector: "Energy",
    ltp: 1450.5,
    open: 1440,
    high: 1460,
    low: 1435,
    prev_close: 1432.6,
    pct_change: 1.25,
    gap_pct: 0.5,
    volume: 1200000,
    relative_volume: 1.8,
    label: "Bullish",
    tone: "bull",
    confidence: "Medium",
    summary: "Buyers appear stronger based on available indicators.",
    reasons: [{ key: "vwap", text: "Price above VWAP." }],
    tags: ["Bullish", "Positive Change"],
    data_status: "cached",
    stale: false,
    observed_at: "2026-01-02T10:00:00+00:00",
    last_closed_candle_at: "2026-01-02T09:55:00+00:00",
  };

  const signalsConfig = {
    disclaimer: "research only",
    labels: [{ label: "Bullish", tone: "bull", explanation: "up" }],
    indicator_guide: [{ key: "rsi", name: "RSI", simple: "Momentum gauge." }],
    universes: [
      { key: "nifty50", index_code: "NIFTY50", exchange: "NSE", name: "NIFTY 50", requires_dataset: true, dataset: null },
    ],
    exchange_options: [{ value: "NSE", label: "NSE" }],
    timeframes: ["5m"],
    data_statuses: {},
    constituents_note: "note",
  };

  const signalsFeed = {
    items: [signalCard],
    total: 1,
    limit: 12,
    offset: 0,
    universe_size: 11,
    scanned: 1,
    scan_limit: 40,
    truncated: false,
    universe_meta: { universe: "all" },
    status_counts: { cached: 1 },
    market_status: { state: "CLOSED", is_open: false, is_trading_day: true, timezone: "Asia/Kolkata", local_time: "", calendar_source: "weekday_fallback", calendar_verified: false },
    error: null,
    disclaimer: "research only",
  };

  const signalsOverview = {
    market_status: { state: "CLOSED", is_open: false },
    sample_size: 1,
    universe_size: 11,
    exchange: "NSE",
    breadth: { bullish: 1, bearish: 0, neutral: 0, unavailable: 0, bullish_pct: 100, bearish_pct: 0, by_label: {} },
    top_bullish: [signalCard],
    top_bearish: [],
    status_counts: { cached: 1 },
    error: null,
    note: "sample note",
    disclaimer: "",
  };

  const scalperConfig = {
    disclaimer: "research",
    fields: { rsi: "RSI (14)", above_vwap: "Price Above VWAP", market_cap_cr: "Market Cap" },
    fundamental_fields: ["market_cap_cr"],
    technical_fields: ["rsi"],
    flag_fields: ["above_vwap"],
    fundamental_presets: [{ key: "mc", name: "Market Cap Band", description: "4k-12k", query: { op: "AND", conditions: [{ field: "market_cap_cr", op: "between", value: [4000, 12000] }], groups: [] } }],
    preset_strategies: [{ key: "mom", name: "Intraday Momentum", description: "momentum", query: { op: "AND", conditions: [{ field: "rsi", op: "gt", value: 55 }], groups: [] } }],
    operators: ["gt", "lt", "between"],
    timeframes: ["5m"],
    score_weights: { trend_strength: 0.2 },
    angelone: { enabled: false, configured: false, historical_enabled: false, stream_enabled: false, market_data_only: true },
    data_statuses: {},
    fundamentals_note: "operator dataset",
  };

  return {
    ...actual,
    signalsApi: {
      config: vi.fn().mockResolvedValue(signalsConfig),
      overview: vi.fn().mockResolvedValue(signalsOverview),
      feed: vi.fn().mockResolvedValue(signalsFeed),
      detail: vi.fn(),
      constituentStatus: vi.fn().mockResolvedValue([]),
      importConstituents: vi.fn(),
    },
    scalperApi: {
      config: vi.fn().mockResolvedValue(scalperConfig),
      overview: vi.fn().mockResolvedValue({ market_status: { state: "CLOSED", is_open: false }, breadth: { evaluated: 0 } }),
      screen: vi.fn(),
      stock: vi.fn(),
      instruments: vi.fn().mockResolvedValue([]),
      masterSearch: vi.fn(),
      resolve: vi.fn(),
      listScreens: vi.fn().mockResolvedValue([]),
      createScreen: vi.fn(),
      updateScreen: vi.fn(),
      deleteScreen: vi.fn(),
      listAlerts: vi.fn().mockResolvedValue([]),
      createAlert: vi.fn(),
      updateAlert: vi.fn(),
      deleteAlert: vi.fn(),
      alertEvents: vi.fn().mockResolvedValue([]),
      evaluateAlerts: vi.fn(),
      watchlists: vi.fn().mockResolvedValue([]),
      fundamentals: vi.fn(),
      importFundamentals: vi.fn(),
    },
    watchlistsApi: {
      list: vi.fn().mockResolvedValue([]),
      create: vi.fn(),
      remove: vi.fn(),
      addItem: vi.fn(),
      updateItem: vi.fn(),
      removeItem: vi.fn(),
    },
  };
});

function renderPage(ui: React.ReactElement) {
  return render(
    <MemoryRouter>
      <ToastProvider>
        <ConfirmProvider>{ui}</ConfirmProvider>
      </ToastProvider>
    </MemoryRouter>,
  );
}

describe("Market Signals page", () => {
  beforeEach(() => vi.clearAllMocks());

  it("mounts, loads config/feed and renders a stock card with its label", async () => {
    renderPage(<SignalsPage />);
    expect(await screen.findByRole("heading", { name: /Market Signals/i })).toBeInTheDocument();
    expect((await screen.findAllByText("RELIANCE")).length).toBeGreaterThan(0);
    expect(screen.getByText(/Buyers appear stronger/i)).toBeInTheDocument();
    expect(screen.getByText(/NIFTY 50/)).toBeInTheDocument();
  });
});

describe("Scalper page", () => {
  beforeEach(() => vi.clearAllMocks());

  it("mounts, loads the field catalog and renders presets and the query builder", async () => {
    renderPage(<ScalperPage />);
    expect(await screen.findByRole("heading", { name: /Scalper Mode/i })).toBeInTheDocument();
    expect(await screen.findByText("Intraday Momentum")).toBeInTheDocument();
    expect(screen.getByText("Market Cap Band")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Run screen/i })).toBeInTheDocument();
  });
});
