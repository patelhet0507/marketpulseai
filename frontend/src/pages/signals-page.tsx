import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  BookmarkPlus,
  Check,
  ChevronDown,
  Database,
  ExternalLink,
  LayoutGrid,
  List,
  RefreshCw,
  Rows3,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Timer,
} from "lucide-react";
import { SegmentedTabs } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { DataStatusBadge, SignalBadge, ConfidenceBadge, PriceChange } from "@/components/market/badges";
import { SignalDetailModal } from "@/components/signals/signal-detail-modal";
import { ConstituentsModal } from "@/components/signals/constituents-modal";
import { SaveToWatchlistModal } from "@/components/market/save-to-watchlist-modal";
import { useToast } from "@/components/feedback/toast";
import { useAuth } from "@/lib/auth";
import { describeError } from "@/lib/errors";
import { cn } from "@/lib/utils";
import {
  signalsApi,
  watchlistsApi,
  formatPrice,
  formatNumber,
  formatCompact,
  formatTime,
  type SignalCard,
  type SignalConfig,
  type SignalFeedResponse,
  type SignalOverview,
  type Watchlist,
} from "@/lib/market-tools";

type ViewMode = "cards" | "list" | "table";

const LABEL_FILTERS = [
  "Bullish",
  "Bearish",
  "Neutral",
  "Strong Momentum",
  "High Volatility",
  "Sideways",
  "Breakout Watch",
  "Breakdown Watch",
  "Positive Change",
  "Negative Change",
  "Volume Expansion",
];

const SELECTED_STORAGE_KEY = "mp.signals.selected.v1";

interface MoreFilters {
  priceMin: string;
  priceMax: string;
  minMcap: string;
  sector: string;
}

const EMPTY_MORE_FILTERS: MoreFilters = { priceMin: "", priceMax: "", minMcap: "", sector: "" };

const SORT_OPTIONS = [
  { value: "signal", label: "Signal strength" },
  { value: "gainers", label: "Top gainers" },
  { value: "losers", label: "Top losers" },
  { value: "volume", label: "Highest volume" },
  { value: "momentum", label: "Highest momentum" },
  { value: "volatility", label: "Highest volatility" },
  { value: "updated", label: "Latest update" },
  { value: "ticker", label: "Symbol A–Z" },
];

export default function SignalsPage() {
  const toast = useToast();
  const { hasPermission } = useAuth();
  const canManageSources = hasPermission("settings:manage");

  const [config, setConfig] = useState<SignalConfig | null>(null);
  const [overview, setOverview] = useState<SignalOverview | null>(null);
  const [feed, setFeed] = useState<SignalFeedResponse | null>(null);
  const [watchlists, setWatchlists] = useState<Watchlist[]>([]);

  const [exchange, setExchange] = useState("NSE");
  const [universe, setUniverse] = useState("all");
  const [watchlistId, setWatchlistId] = useState<string>("");
  const [view, setView] = useState<ViewMode>("cards");
  const [sort, setSort] = useState("signal");
  const [labels, setLabels] = useState<string[]>([]);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [limit] = useState(12);
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(SELECTED_STORAGE_KEY);
      return raw ? (JSON.parse(raw) as string[]) : [];
    } catch {
      return [];
    }
  });
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [filterDraft, setFilterDraft] = useState<MoreFilters>(EMPTY_MORE_FILTERS);
  const [moreFilters, setMoreFilters] = useState<MoreFilters>(EMPTY_MORE_FILTERS);

  useEffect(() => {
    try {
      localStorage.setItem(SELECTED_STORAGE_KEY, JSON.stringify(selectedIds));
    } catch {
      /* storage unavailable */
    }
  }, [selectedIds]);

  const toggleSelected = useCallback((id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }, []);

  const [loadingConfig, setLoadingConfig] = useState(true);
  const [loadingFeed, setLoadingFeed] = useState(true);
  const [feedError, setFeedError] = useState<string | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [selected, setSelected] = useState<SignalCard | null>(null);
  const [saveTarget, setSaveTarget] = useState<SignalCard | null>(null);
  const [constituentsOpen, setConstituentsOpen] = useState(false);
  const requestId = useRef(0);

  // Debounce search.
  useEffect(() => {
    const id = window.setTimeout(() => {
      setSearch(searchInput.trim());
      setOffset(0);
    }, 350);
    return () => window.clearTimeout(id);
  }, [searchInput]);

  useEffect(() => {
    signalsApi
      .config()
      .then(setConfig)
      .catch((err) => {
        const d = describeError(err, { area: "signals" });
        toast.error(d.title, d.message);
      })
      .finally(() => setLoadingConfig(false));
    watchlistsApi
      .list()
      .then(setWatchlists)
      .catch(() => undefined);
  }, [toast]);

  const loadOverview = useCallback(async () => {
    try {
      const data = await signalsApi.overview(exchange === "ALL" ? "ALL" : exchange, 25);
      setOverview(data);
      setOverviewError(null);
    } catch (err) {
      const d = describeError(err, { area: "signals" });
      setOverviewError(d.message);
    }
  }, [exchange]);

  const loadFeed = useCallback(
    async (silent = false) => {
      const id = ++requestId.current;
      if (!silent) setLoadingFeed(true);
      setFeedError(null);
      try {
        const data = await signalsApi.feed({
          exchange,
          universe,
          watchlist_id: universe === "watchlist" ? watchlistId || null : null,
          instrument_ids: universe === "selected" ? selectedIds : [],
          labels,
          q: search || null,
          price_min: moreFilters.priceMin ? Number(moreFilters.priceMin) : null,
          price_max: moreFilters.priceMax ? Number(moreFilters.priceMax) : null,
          min_market_cap_cr: moreFilters.minMcap ? Number(moreFilters.minMcap) : null,
          sector: moreFilters.sector.trim() || null,
          sort,
          limit,
          offset,
          scan_limit: 40,
          timeframe: "5m",
        });
        if (requestId.current === id) setFeed(data);
      } catch (err) {
        if (requestId.current !== id) return;
        const d = describeError(err, { area: "signals", action: "load market signals" });
        setFeedError(d.message);
        if (!silent) toast.error(d.title, d.message);
      } finally {
        if (requestId.current === id && !silent) setLoadingFeed(false);
      }
    },
    [exchange, universe, watchlistId, labels, search, sort, limit, offset, selectedIds, moreFilters, toast],
  );

  useEffect(() => {
    void loadFeed();
  }, [loadFeed]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  // Rate-limit-aware auto refresh (30s), paused when tab hidden.
  useEffect(() => {
    if (!autoRefresh) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void loadFeed(true);
        void loadOverview();
      }
    }, 30000);
    return () => window.clearInterval(id);
  }, [autoRefresh, loadFeed, loadOverview]);

  const toggleLabel = (label: string) => {
    setOffset(0);
    setLabels((prev) => (prev.includes(label) ? prev.filter((l) => l !== label) : [...prev, label]));
  };

  const universeOptions = useMemo(() => {
    const opts: { value: string; label: string; disabled?: boolean; hint?: string }[] = [
      { value: "all", label: "All available stocks" },
      {
        value: "selected",
        label: `Individually selected (${selectedIds.length})`,
        disabled: selectedIds.length === 0,
        hint: "Use the check icon on any stock card to build your selection.",
      },
    ];
    config?.universes.forEach((u) => {
      opts.push({
        value: u.key,
        label: u.dataset?.count ? `${u.name} (${u.dataset.count})` : `${u.name} · dataset needed`,
        disabled: !u.dataset?.count,
        hint: u.dataset?.count
          ? `Dataset ${u.dataset.dataset_date ?? ""} · ${u.dataset.dataset_source ?? ""}`
          : "An administrator must import the dated constituent dataset first.",
      });
    });
    opts.push({ value: "watchlist", label: "Custom watchlist" });
    return opts;
  }, [config, selectedIds.length]);

  const activeFilterCount =
    (moreFilters.priceMin ? 1 : 0) +
    (moreFilters.priceMax ? 1 : 0) +
    (moreFilters.minMcap ? 1 : 0) +
    (moreFilters.sector ? 1 : 0);

  const items = feed?.items ?? [];

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-accent/30 bg-accent/10">
              <Activity className="h-5 w-5 text-accent" />
            </span>
            <h1 className="text-xl font-bold tracking-tight text-ink sm:text-2xl">Market Signals</h1>
          </div>
          <p className="mt-1.5 max-w-2xl text-xs leading-5 text-muted sm:text-sm">
            Simple, plain-English signals for NSE &amp; BSE stocks. Labels need several agreeing confirmations —
            never one indicator alone. Research only; no orders are placed.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={autoRefresh ? "bull" : "secondary"}
            size="sm"
            onClick={() => setAutoRefresh((v) => !v)}
            title="Refresh every 30 seconds while this tab is visible"
          >
            <Timer className="h-4 w-4" /> Auto {autoRefresh ? "on" : "off"}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => void loadFeed()} disabled={loadingFeed}>
            <RefreshCw className={cn("h-4 w-4", loadingFeed && "animate-spin")} /> Refresh
          </Button>
          {canManageSources && (
            <Button variant="outline" size="sm" onClick={() => setConstituentsOpen(true)}>
              <Database className="h-4 w-4" /> Constituent data
            </Button>
          )}
        </div>
      </div>

      {/* Market status + overview */}
      <OverviewStrip overview={overview} loading={!overview && !overviewError} error={overviewError} onRetry={loadOverview} onPick={setSelected} />

      {/* Controls */}
      <div className="panel space-y-3 p-3.5 sm:p-4">
        <div className="flex flex-col gap-3 xl:flex-row xl:items-center">
          <SegmentedTabs
            options={[
              { value: "NSE", label: "NSE" },
              { value: "BSE", label: "BSE" },
              { value: "ALL", label: "NSE + BSE" },
            ]}
            value={exchange}
            onChange={(v) => {
              setExchange(v);
              setOffset(0);
            }}
          />
          <div className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
            <Input
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search company or symbol, e.g. Reliance / TCS"
              className="pl-9"
              aria-label="Search stocks"
            />
          </div>
          <div className="flex items-center gap-2">
            <div className="relative">
              <select
                value={universe}
                onChange={(e) => {
                  setUniverse(e.target.value);
                  setOffset(0);
                }}
                aria-label="Market universe"
                className="h-9 max-w-[220px] appearance-none truncate rounded-lg border border-line bg-panel2 pl-3 pr-8 text-xs font-medium text-ink focus-ring"
              >
                {universeOptions.map((o) => (
                  <option key={o.value} value={o.value} disabled={o.disabled} title={o.hint}>
                    {o.label}
                  </option>
                ))}
              </select>
              <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
            </div>
            <div className="relative">
              <select
                value={sort}
                onChange={(e) => {
                  setSort(e.target.value);
                  setOffset(0);
                }}
                aria-label="Sort stocks"
                className="h-9 appearance-none rounded-lg border border-line bg-panel2 pl-3 pr-8 text-xs font-medium text-ink focus-ring"
              >
                {SORT_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
              <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
            </div>
            <div className="relative">
              <Button
                variant={activeFilterCount > 0 ? "bull" : "outline"}
                size="sm"
                className="h-9"
                onClick={() => {
                  setFilterDraft(moreFilters);
                  setFiltersOpen((v) => !v);
                }}
                aria-expanded={filtersOpen}
              >
                <SlidersHorizontal className="h-4 w-4" />
                Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
              </Button>
              {filtersOpen && (
                <div className="absolute right-0 z-40 mt-2 w-72 rounded-xl border border-line bg-panel p-3.5 shadow-panel">
                  <p className="mb-2.5 text-xs font-bold text-ink">Price, size &amp; sector</p>
                  <div className="grid grid-cols-2 gap-2">
                    <label className="block">
                      <span className="mb-1 block text-[10px] uppercase tracking-wider text-muted">Min price ₹</span>
                      <Input type="number" min={0} value={filterDraft.priceMin} onChange={(e) => setFilterDraft((f) => ({ ...f, priceMin: e.target.value }))} />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-[10px] uppercase tracking-wider text-muted">Max price ₹</span>
                      <Input type="number" min={0} value={filterDraft.priceMax} onChange={(e) => setFilterDraft((f) => ({ ...f, priceMax: e.target.value }))} />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-[10px] uppercase tracking-wider text-muted">Min mkt cap ₹Cr</span>
                      <Input type="number" min={0} value={filterDraft.minMcap} onChange={(e) => setFilterDraft((f) => ({ ...f, minMcap: e.target.value }))} />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-[10px] uppercase tracking-wider text-muted">Sector contains</span>
                      <Input value={filterDraft.sector} onChange={(e) => setFilterDraft((f) => ({ ...f, sector: e.target.value }))} placeholder="e.g. Financials" />
                    </label>
                  </div>
                  <div className="mt-3 flex justify-between gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setFilterDraft(EMPTY_MORE_FILTERS);
                        setMoreFilters(EMPTY_MORE_FILTERS);
                        setOffset(0);
                      }}
                    >
                      Reset
                    </Button>
                    <Button
                      size="sm"
                      onClick={() => {
                        setMoreFilters(filterDraft);
                        setOffset(0);
                        setFiltersOpen(false);
                      }}
                    >
                      Apply filters
                    </Button>
                  </div>
                </div>
              )}
            </div>
            <div className="flex overflow-hidden rounded-lg border border-line">
              {([
                { v: "cards", icon: LayoutGrid },
                { v: "list", icon: Rows3 },
                { v: "table", icon: List },
              ] as const).map(({ v, icon: Icon }) => (
                <button
                  key={v}
                  type="button"
                  aria-label={`${v} view`}
                  onClick={() => setView(v)}
                  className={cn(
                    "flex h-9 w-9 items-center justify-center transition-colors",
                    view === v ? "bg-accent/15 text-accent" : "bg-panel2 text-muted hover:text-ink",
                  )}
                >
                  <Icon className="h-4 w-4" />
                </button>
              ))}
            </div>
          </div>
        </div>

        {universe === "watchlist" && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line/70 bg-bg/40 p-2.5">
            <BookmarkPlus className="ml-1 h-4 w-4 text-warn" />
            <select
              value={watchlistId}
              onChange={(e) => {
                setWatchlistId(e.target.value);
                setOffset(0);
              }}
              aria-label="Choose watchlist"
              className="h-8 min-w-[200px] flex-1 rounded-md border border-line bg-panel2 px-2 text-xs text-ink focus-ring sm:flex-none"
            >
              <option value="">Select a watchlist…</option>
              {watchlists.map((wl) => (
                <option key={wl.id} value={wl.id}>{wl.name} ({wl.items?.length ?? 0})</option>
              ))}
            </select>
            {watchlists.length === 0 && (
              <span className="text-[11px] text-muted">No watchlists yet — open a stock and tap “Save to list”.</span>
            )}
            <Link to="/watchlists" className="ml-auto inline-flex items-center gap-1 text-[11px] font-semibold text-accent hover:underline">
              Manage lists <ExternalLink className="h-3 w-3" />
            </Link>
          </div>
        )}

        {universe === "selected" && (
          <div className="flex items-center gap-2 rounded-lg border border-accent/25 bg-accent/5 px-3 py-2 text-[11px] text-muted">
            <Check className="h-3.5 w-3.5 text-accent" />
            {selectedIds.length} stock{selectedIds.length === 1 ? "" : "s"} selected on this device. Use the check icon on cards to add or remove.
            <button type="button" className="ml-auto font-semibold text-accent hover:underline" onClick={() => setSelectedIds([])}>
              Clear selection
            </button>
          </div>
        )}

        {/* Label filter chips */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[10px] font-bold uppercase tracking-wider text-muted">Filter</span>
          {LABEL_FILTERS.map((label) => {
            const active = labels.includes(label);
            return (
              <button
                key={label}
                type="button"
                onClick={() => toggleLabel(label)}
                aria-pressed={active}
                className={cn(
                  "focus-ring rounded-full border px-2.5 py-1 text-[10px] font-semibold transition-all",
                  active
                    ? "border-accent/60 bg-accent/20 text-ink"
                    : "border-line bg-panel2 text-muted hover:border-accent/30 hover:text-ink",
                )}
              >
                {label}
              </button>
            );
          })}
          {labels.length > 0 && (
            <button
              type="button"
              onClick={() => setLabels([])}
              className="text-[10px] font-semibold text-accent underline-offset-2 hover:underline"
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {/* Feed meta */}
      {feed && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted">
          <span>
            Scanned <strong className="text-ink">{feed.scanned}</strong> of{" "}
            <strong className="text-ink">{feed.universe_size}</strong> available instruments
          </span>
          <span>{feed.total} shown after filters</span>
          {feed.truncated && (
            <span className="text-warn">Scan capped at {feed.scan_limit} to respect Angel One rate limits — narrow with search, exchange or a watchlist.</span>
          )}
          {feed.error && <span className="text-warn">Provider note: {feed.error}</span>}
          <span className="ml-auto hidden items-center gap-1 sm:flex">
            <ShieldCheck className="h-3.5 w-3.5 text-bull" /> Real data only · missing values shown N/A
          </span>
        </div>
      )}

      {/* Content */}
      {loadingFeed && !feed ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-52 w-full rounded-xl" />
          ))}
        </div>
      ) : feedError && !feed ? (
        <ErrorState message={feedError} onRetry={() => void loadFeed()} />
      ) : items.length === 0 ? (
        <EmptyState
          title="No stocks match these filters"
          description="Try clearing a label filter, switching exchange, choosing “All available stocks”, or adding stocks to a watchlist. Signals are withheld when fresh data is unavailable."
          action={
            <Button variant="secondary" size="sm" onClick={() => { setLabels([]); setSearchInput(""); setSearch(""); setUniverse("all"); }}>
              Reset filters
            </Button>
          }
        />
      ) : view === "cards" ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((card) => (
            <SignalCardView
              key={card.instrument_id}
              card={card}
              onOpen={() => setSelected(card)}
              onSave={() => setSaveTarget(card)}
              selected={selectedIds.includes(card.instrument_id)}
              onToggleSelect={() => toggleSelected(card.instrument_id)}
            />
          ))}
        </div>
      ) : view === "list" ? (
        <div className="space-y-2">
          {items.map((card) => (
            <SignalRow
              key={card.instrument_id}
              card={card}
              onOpen={() => setSelected(card)}
              onSave={() => setSaveTarget(card)}
              selected={selectedIds.includes(card.instrument_id)}
              onToggleSelect={() => toggleSelected(card.instrument_id)}
            />
          ))}
        </div>
      ) : (
        <SignalTable
          cards={items}
          onOpen={setSelected}
          onSave={setSaveTarget}
          selectedIds={selectedIds}
          onToggleSelect={toggleSelected}
        />
      )}

      {feed && feed.total > limit && (
        <div className="panel overflow-hidden">
          <Pagination total={feed.total} limit={limit} offset={offset} onChange={setOffset} />
        </div>
      )}

      <p className="rounded-xl border border-line/70 bg-panel/60 px-4 py-3 text-[10px] leading-5 text-muted">
        {feed?.disclaimer ?? config?.disclaimer}
      </p>

      <SignalDetailModal
        instrumentId={selected?.instrument_id ?? null}
        ticker={selected?.ticker}
        onClose={() => setSelected(null)}
      />
      <SaveToWatchlistModal
        open={saveTarget !== null}
        onClose={() => setSaveTarget(null)}
        instrumentId={saveTarget?.instrument_id ?? null}
        ticker={saveTarget?.ticker}
      />
      <ConstituentsModal open={constituentsOpen} onClose={() => setConstituentsOpen(false)} onImported={() => { void loadFeed(); }} />
    </div>
  );
}

// ---------------- Overview strip ----------------

function OverviewStrip({
  overview,
  loading,
  error,
  onRetry,
  onPick,
}: {
  overview: SignalOverview | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onPick: (card: SignalCard) => void;
}) {
  if (loading) {
    return (
      <div className="grid gap-3 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-28 rounded-xl" />
        ))}
      </div>
    );
  }
  if (error || !overview) {
    return (
      <div className="panel p-4">
        <ErrorState message={error ?? "Overview unavailable"} onRetry={onRetry} />
      </div>
    );
  }
  const b = overview.breadth ?? {};
  const stats = [
    { label: "Monitored sample", value: String(overview.sample_size), sub: `of ${overview.universe_size} available` },
    { label: "Bullish", value: String(b.bullish), sub: b.bullish_pct != null ? `${b.bullish_pct}% of ready` : "—", tone: "text-bull" },
    { label: "Bearish", value: String(b.bearish), sub: b.bearish_pct != null ? `${b.bearish_pct}% of ready` : "—", tone: "text-bear" },
    { label: "Neutral / No signal", value: `${b.neutral} / ${b.unavailable}`, sub: "mixed or insufficient data", tone: "text-muted" },
  ];
  return (
    <div className="grid gap-3 lg:grid-cols-4">
      <div className="panel p-4 lg:col-span-1">
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-1">
          {stats.map((s) => (
            <div key={s.label} className="rounded-lg border border-line/60 bg-bg/30 px-3 py-2">
              <p className="text-[10px] uppercase tracking-wider text-muted">{s.label}</p>
              <p className={cn("mono text-xl font-bold", s.tone ?? "text-ink")}>{s.value}</p>
              <p className="text-[10px] text-muted">{s.sub}</p>
            </div>
          ))}
        </div>
      </div>
      <div className="panel p-4 lg:col-span-3">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-xs font-bold uppercase tracking-wider text-muted">Top signals in sample</h2>
          <DataStatusBadge status={overview.error ? "unavailable" : "live"} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <TopList title="Bullish leaders" cards={overview.top_bullish ?? []} icon={<ArrowUpRight className="h-3.5 w-3.5 text-bull" />} onPick={onPick} />
          <TopList title="Bearish leaders" cards={overview.top_bearish ?? []} icon={<ArrowDownRight className="h-3.5 w-3.5 text-bear" />} onPick={onPick} />
        </div>
        <p className="mt-2 text-[10px] text-muted">{overview.note}</p>
      </div>
    </div>
  );
}

function TopList({ title, cards, icon, onPick }: { title: string; cards: SignalCard[]; icon: React.ReactNode; onPick: (c: SignalCard) => void }) {
  return (
    <div>
      <p className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-ink">{icon}{title}</p>
      {cards.length === 0 ? (
        <p className="rounded-lg border border-dashed border-line px-3 py-3 text-[11px] text-muted">No qualifying signals in this sample.</p>
      ) : (
        <ul className="space-y-1">
          {cards.map((c) => (
            <li key={c.instrument_id}>
              <button
                type="button"
                onClick={() => onPick(c)}
                className="focus-ring flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-white/5"
              >
                <span className="w-20 truncate text-xs font-bold text-ink">{c.ticker}</span>
                <SignalBadge label={c.label} tone={c.tone} size="sm" withDot={false} />
                <span className="ml-auto"><PriceChange value={c.pct_change} /></span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------- Card / row / table ----------------

function SelectButton({ selected, onToggle, label }: { selected: boolean; onToggle: () => void; label: string }) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-pressed={selected}
      aria-label={label}
      title={selected ? "Remove from selected stocks" : "Add to selected stocks"}
      className={cn(
        "focus-ring rounded-md p-1.5 transition-colors",
        selected ? "bg-accent/20 text-accent" : "text-muted hover:bg-accent/10 hover:text-accent",
      )}
    >
      {selected ? <Check className="h-4 w-4" /> : <Check className="h-4 w-4 opacity-40" />}
    </button>
  );
}

function CardShell({ card, onOpen, onSave, selected, onToggleSelect, children }: {
  card: SignalCard;
  onOpen: () => void;
  onSave: () => void;
  selected: boolean;
  onToggleSelect: () => void;
  children: React.ReactNode;
}) {
  return (
    <article className="panel group flex flex-col gap-3 p-4 transition-all hover:border-accent/35 hover:shadow-glow">
      <div className="flex items-start justify-between gap-2">
        <button type="button" onClick={onOpen} className="min-w-0 text-left focus-ring rounded">
          <h3 className="truncate text-sm font-bold text-ink group-hover:text-accent">{card.ticker}</h3>
          <p className="truncate text-[11px] text-muted">{card.name}</p>
        </button>
        <div className="flex shrink-0 items-center gap-1">
          <DataStatusBadge status={card.data_status} />
          <SelectButton selected={selected} onToggle={onToggleSelect} label={`Select ${card.ticker}`} />
          <button
            type="button"
            onClick={onSave}
            aria-label={`Save ${card.ticker} to watchlist`}
            className="focus-ring rounded-md p-1.5 text-muted transition-colors hover:bg-warn/10 hover:text-warn"
          >
            <BookmarkPlus className="h-4 w-4" />
          </button>
        </div>
      </div>
      {children}
    </article>
  );
}

function SignalCardView({ card, onOpen, onSave, selected, onToggleSelect }: {
  card: SignalCard;
  onOpen: () => void;
  onSave: () => void;
  selected: boolean;
  onToggleSelect: () => void;
}) {
  return (
    <CardShell card={card} onOpen={onOpen} onSave={onSave} selected={selected} onToggleSelect={onToggleSelect}>
      <div className="flex items-end justify-between gap-2">
        <div>
          <p className="mono text-xl font-bold text-ink">{formatPrice(card.ltp)}</p>
          <PriceChange value={card.pct_change} className="text-sm" />
        </div>
        <SignalBadge label={card.label} tone={card.tone} />
      </div>
      <p className="line-clamp-3 min-h-[3.75rem] text-xs leading-5 text-muted">{card.summary}</p>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted">
        <span>Vol {formatCompact(card.volume)}</span>
        <span>RVol {card.relative_volume != null ? `${formatNumber(card.relative_volume, 2)}x` : "N/A"}</span>
        <span>{formatTime(card.observed_at)} IST</span>
        <ConfidenceBadge confidence={card.confidence} />
      </div>
      <button type="button" onClick={onOpen} className="mt-auto text-left text-[11px] font-semibold text-accent hover:underline focus-ring rounded">
        View details &amp; chart →
      </button>
    </CardShell>
  );
}

function SignalRow({ card, onOpen, onSave, selected, onToggleSelect }: {
  card: SignalCard;
  onOpen: () => void;
  onSave: () => void;
  selected: boolean;
  onToggleSelect: () => void;
}) {
  return (
    <div className="panel flex items-center gap-3 px-3.5 py-3 transition-colors hover:border-accent/30 sm:gap-4">
      <SelectButton selected={selected} onToggle={onToggleSelect} label={`Select ${card.ticker}`} />
      <button type="button" onClick={onOpen} className="min-w-0 flex-1 text-left focus-ring rounded">
        <div className="flex items-center gap-2">
          <span className="text-sm font-bold text-ink">{card.ticker}</span>
          <span className="hidden text-[10px] text-muted sm:inline">{card.exchange}</span>
          <SignalBadge label={card.label} tone={card.tone} size="sm" />
        </div>
        <p className="mt-0.5 hidden truncate text-[11px] text-muted md:block">{card.summary}</p>
      </button>
      <div className="hidden w-24 text-right sm:block">
        <p className="mono text-sm font-semibold text-ink">{formatPrice(card.ltp)}</p>
        <PriceChange value={card.pct_change} />
      </div>
      <div className="hidden w-20 text-right lg:block">
        <p className="text-[10px] text-muted">RVol</p>
        <p className="mono text-xs text-ink">{card.relative_volume != null ? `${formatNumber(card.relative_volume, 1)}x` : "N/A"}</p>
      </div>
      <div className="hidden w-24 xl:block"><ConfidenceBadge confidence={card.confidence} /></div>
      <DataStatusBadge status={card.data_status} className="hidden md:inline-flex" />
      <button type="button" onClick={onSave} aria-label="Save to watchlist" className="rounded-md p-1.5 text-muted hover:bg-warn/10 hover:text-warn focus-ring">
        <BookmarkPlus className="h-4 w-4" />
      </button>
    </div>
  );
}

function SignalTable({ cards, onOpen, onSave, selectedIds, onToggleSelect }: {
  cards: SignalCard[];
  onOpen: (c: SignalCard) => void;
  onSave: (c: SignalCard) => void;
  selectedIds: string[];
  onToggleSelect: (id: string) => void;
}) {
  return (
    <div className="panel overflow-x-auto">
      <table className="w-full min-w-[900px] text-left text-xs">
        <thead>
          <tr className="border-b border-line text-[10px] uppercase tracking-wider text-muted">
            <th className="w-10 px-3 py-3" />
            <th className="px-4 py-3 font-semibold">Stock</th>
            <th className="px-3 py-3 text-right font-semibold">Price</th>
            <th className="px-3 py-3 text-right font-semibold">Change</th>
            <th className="px-3 py-3 font-semibold">Signal</th>
            <th className="px-3 py-3 font-semibold">Confidence</th>
            <th className="px-3 py-3 text-right font-semibold">Volume</th>
            <th className="px-3 py-3 text-right font-semibold">RVol</th>
            <th className="px-3 py-3 font-semibold">Updated</th>
            <th className="px-3 py-3 font-semibold">Status</th>
            <th className="px-3 py-3" />
          </tr>
        </thead>
        <tbody>
          {cards.map((c) => (
            <tr key={c.instrument_id} className="border-b border-line/40 transition-colors last:border-0 hover:bg-white/[0.03]">
              <td className="px-2 py-2.5">
                <SelectButton selected={selectedIds.includes(c.instrument_id)} onToggle={() => onToggleSelect(c.instrument_id)} label={`Select ${c.ticker}`} />
              </td>
              <td className="px-4 py-2.5">
                <button type="button" onClick={() => onOpen(c)} className="text-left focus-ring rounded">
                  <span className="block font-bold text-ink hover:text-accent">{c.ticker}</span>
                  <span className="block max-w-[180px] truncate text-[10px] text-muted">{c.name} · {c.exchange}</span>
                </button>
              </td>
              <td className="mono px-3 py-2.5 text-right text-ink">{formatPrice(c.ltp)}</td>
              <td className="px-3 py-2.5 text-right"><PriceChange value={c.pct_change} /></td>
              <td className="px-3 py-2.5"><SignalBadge label={c.label} tone={c.tone} size="sm" /></td>
              <td className="px-3 py-2.5"><ConfidenceBadge confidence={c.confidence} /></td>
              <td className="mono px-3 py-2.5 text-right text-muted">{formatCompact(c.volume)}</td>
              <td className="mono px-3 py-2.5 text-right text-muted">{c.relative_volume != null ? `${formatNumber(c.relative_volume, 2)}x` : "N/A"}</td>
              <td className="px-3 py-2.5 text-muted">{formatTime(c.observed_at)}</td>
              <td className="px-3 py-2.5"><DataStatusBadge status={c.data_status} /></td>
              <td className="px-3 py-2.5 text-right">
                <button type="button" onClick={() => onSave(c)} aria-label="Save to watchlist" className="rounded-md p-1.5 text-muted hover:bg-warn/10 hover:text-warn focus-ring">
                  <BookmarkPlus className="h-4 w-4" />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
