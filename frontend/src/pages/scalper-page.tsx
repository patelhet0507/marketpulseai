import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Filter,
  Info,
  Play,
  RefreshCw,
  Settings2,
  ShieldCheck,
} from "lucide-react";
import { SegmentedTabs } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { DataStatusBadge } from "@/components/market/badges";
import { QueryBuilder, cleanQuery, countQueryConditions } from "@/components/scalper/query-builder";
import { ScalperDetailModal } from "@/components/scalper/scalper-detail-modal";
import { WatchlistsTab, AlertsTab, SavedScreensTab } from "@/components/scalper/scalper-tabs";
import { useToast } from "@/components/feedback/toast";
import { describeError } from "@/lib/errors";
import { cn } from "@/lib/utils";
import {
  scalperApi,
  formatPrice,
  formatNumber,
  type QueryNode,
  type SavedScreen,
  type ScreenRow,
  type ScalperConfig,
  type Watchlist,
} from "@/lib/market-tools";

type Tab = "screener" | "watchlists" | "alerts" | "saved";

const DEFAULT_QUERY: QueryNode = {
  op: "AND",
  conditions: [{ field: "rsi", op: "between", value: [45, 75] }],
  groups: [],
};

interface ColumnDef {
  key: string;
  label: string;
  optional?: boolean;
  sortable?: boolean;
  render: (row: ScreenRow) => React.ReactNode;
  sortValue?: (row: ScreenRow) => number | string | null;
}

const num = (row: ScreenRow, key: string): number | null => {
  const v = row.values?.[key];
  return typeof v === "number" && Number.isFinite(v) ? v : null;
};

const COLUMNS: ColumnDef[] = [
  {
    key: "ticker", label: "Stock", sortable: true,
    sortValue: (r) => r.ticker,
    render: (r) => (
      <div>
        <p className="font-bold text-ink">{r.ticker}</p>
        <p className="max-w-[170px] truncate text-[10px] font-normal text-muted">{r.name} · {r.exchange}</p>
      </div>
    ),
  },
  {
    key: "ltp", label: "LTP", sortable: true,
    sortValue: (r) => num(r, "ltp"),
    render: (r) => <span className="mono text-ink">{formatPrice(num(r, "ltp"))}</span>,
  },
  {
    key: "pct_change", label: "Chg %", sortable: true,
    sortValue: (r) => num(r, "pct_change"),
    render: (r) => {
      const v = num(r, "pct_change");
      return <span className={cn("mono font-semibold", v == null ? "text-muted" : v >= 0 ? "text-bull" : "text-bear")}>{v == null ? "N/A" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`}</span>;
    },
  },
  {
    key: "score", label: "Score", sortable: true,
    sortValue: (r) => r.score?.score,
    render: (r) => (
      <span className={cn("mono inline-flex h-7 min-w-9 items-center justify-center rounded-md border px-1.5 text-xs font-bold",
        r.score?.score == null ? "border-line text-muted" : r.score.score >= 65 ? "border-bull/40 bg-bull/10 text-bull" : r.score.score >= 45 ? "border-warn/40 bg-warn/10 text-warn" : "border-bear/40 bg-bear/10 text-bear")}>
        {r.score?.score == null ? "N/A" : r.score.score.toFixed(0)}
      </span>
    ),
  },
  {
    key: "label", label: "Label", sortable: true,
    sortValue: (r) => r.score?.label,
    render: (r) => <span className="text-[10px] font-bold uppercase tracking-wide text-ink/80">{r.score?.label ?? "N/A"}</span>,
  },
  {
    key: "rsi", label: "RSI", optional: true, sortable: true,
    sortValue: (r) => num(r, "rsi"),
    render: (r) => <span className="mono text-muted">{formatNumber(num(r, "rsi"), 1)}</span>,
  },
  {
    key: "relative_volume", label: "Rel Vol", optional: true, sortable: true,
    sortValue: (r) => num(r, "relative_volume"),
    render: (r) => <span className="mono text-muted">{num(r, "relative_volume") != null ? `${formatNumber(num(r, "relative_volume"), 2)}x` : "N/A"}</span>,
  },
  {
    key: "vwap", label: "VWAP", optional: true, sortable: true,
    sortValue: (r) => num(r, "vwap"),
    render: (r) => <span className="mono text-muted">{formatNumber(num(r, "vwap"), 2)}</span>,
  },
  {
    key: "ema9", label: "EMA9", optional: true, sortable: true,
    sortValue: (r) => num(r, "ema9"),
    render: (r) => <span className="mono text-muted">{formatNumber(num(r, "ema9"), 2)}</span>,
  },
  {
    key: "ema21", label: "EMA21", optional: true, sortable: true,
    sortValue: (r) => num(r, "ema21"),
    render: (r) => <span className="mono text-muted">{formatNumber(num(r, "ema21"), 2)}</span>,
  },
  {
    key: "atr_pct", label: "ATR %", optional: true, sortable: true,
    sortValue: (r) => num(r, "atr_pct"),
    render: (r) => <span className="mono text-muted">{num(r, "atr_pct") != null ? `${formatNumber(num(r, "atr_pct"), 2)}%` : "N/A"}</span>,
  },
  {
    key: "volume", label: "Volume", optional: true, sortable: true,
    sortValue: (r) => num(r, "volume"),
    render: (r) => <span className="mono text-muted">{num(r, "volume") != null ? formatNumber(num(r, "volume"), 0) : "N/A"}</span>,
  },
  {
    key: "market_cap_cr", label: "Mkt Cap ₹Cr", optional: true, sortable: true,
    sortValue: (r) => (r.values?.market_cap_cr as number | null) ?? null,
    render: (r) => <span className="mono text-muted">{r.values?.market_cap_cr != null ? formatNumber(r.values.market_cap_cr as number, 0) : "N/A"}</span>,
  },
  {
    key: "avg_roe_5y", label: "ROE 5Y %", optional: true, sortable: true,
    sortValue: (r) => (r.values?.avg_roe_5y as number | null) ?? null,
    render: (r) => <span className="mono text-muted">{r.values?.avg_roe_5y != null ? formatNumber(r.values.avg_roe_5y as number, 1) : "N/A"}</span>,
  },
  {
    key: "promoter_holding", label: "Promoter %", optional: true, sortable: true,
    sortValue: (r) => (r.values?.promoter_holding as number | null) ?? null,
    render: (r) => <span className="mono text-muted">{r.values?.promoter_holding != null ? formatNumber(r.values.promoter_holding as number, 1) : "N/A"}</span>,
  },
  {
    key: "status", label: "Data", sortable: true,
    sortValue: (r) => r.data_status,
    render: (r) => <DataStatusBadge status={r.data_status} />,
  },
  {
    key: "conditions", label: "Checks",
    render: (r) => {
      const passed = r.conditions.filter((c) => c.status === "pass").length;
      return <span className="text-[10px] font-semibold text-muted">{passed}/{r.conditions.length} pass</span>;
    },
  },
];

const OPTIONAL_KEYS = COLUMNS.filter((c) => c.optional).map((c) => c.key);

export default function ScalperPage() {
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("screener");
  const [config, setConfig] = useState<ScalperConfig | null>(null);
  const [query, setQuery] = useState<QueryNode>(DEFAULT_QUERY);
  const [universe, setUniverse] = useState("nse");
  const [timeframe, setTimeframe] = useState("5m");
  const [maxInstruments, setMaxInstruments] = useState(30);
  const [search, setSearch] = useState("");
  const [scopeWatchlist, setScopeWatchlist] = useState("");
  const [watchlists, setWatchlists] = useState<Watchlist[]>([]);

  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rows, setRows] = useState<ScreenRow[]>([]);
  const [allRows, setAllRows] = useState<ScreenRow[]>([]);
  const [meta, setMeta] = useState<{ evaluated: number; matched: number; universe: number; error: string | null } | null>(null);
  const [showAll, setShowAll] = useState(false);

  const [sortKey, setSortKey] = useState("score");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [visibleOptional, setVisibleOptional] = useState<Set<string>>(new Set(["rsi", "relative_volume"]));
  const [columnsOpen, setColumnsOpen] = useState(false);
  const [page, setPage] = useState(0);
  const pageSize = 15;
  const [expanded, setExpanded] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ id: string; ticker: string } | null>(null);

  const [screens, setScreens] = useState<SavedScreen[]>([]);
  const [screensLoading, setScreensLoading] = useState(false);

  useEffect(() => {
    scalperApi.config().then(setConfig).catch((err) => {
      const d = describeError(err, { area: "scalper" });
      toast.error(d.title, d.message);
    });
    scalperApi.watchlists().then(setWatchlists).catch(() => undefined);
  }, [toast]);

  const loadScreens = useCallback(async () => {
    setScreensLoading(true);
    try {
      setScreens(await scalperApi.listScreens());
    } catch {
      /* saved tab shows its own empty state */
    } finally {
      setScreensLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === "saved") void loadScreens();
  }, [tab, loadScreens]);

  const runScreen = useCallback(async () => {
    const clean = cleanQuery(query);
    if (!clean) {
      toast.warning("Build a valid query", "Add at least one complete condition or nested group.");
      return;
    }
    setRunning(true);
    setError(null);
    try {
      const result = await scalperApi.screen({
        query: clean,
        universe,
        timeframe,
        max_instruments: maxInstruments,
        search: search.trim() || null,
        watchlist_id: scopeWatchlist || null,
        limit: 200,
        offset: 0,
      });
      setRows(result.items);
      setAllRows(result.all_items);
      setMeta({
        evaluated: result.evaluated,
        matched: result.matched_count,
        universe: result.total_universe,
        error: result.error,
      });
      setPage(0);
      setExpanded(null);
      if (result.matched_count === 0) {
        toast.info("No exact matches", "Showing all scanned stocks so you can inspect why conditions failed.");
        setShowAll(true);
      }
    } catch (err) {
      const d = describeError(err, { area: "scalper", action: "run screen" });
      setError(d.message);
      toast.error(d.title, d.message);
    } finally {
      setRunning(false);
    }
  }, [query, universe, timeframe, maxInstruments, search, scopeWatchlist, toast]);

  const applyPreset = (q: QueryNode) => {
    setQuery(JSON.parse(JSON.stringify(q)) as QueryNode);
    setTab("screener");
    toast.info("Preset loaded", "Review the conditions, then run the screen.");
  };

  const sourceRows = showAll ? allRows : rows;
  const visibleColumns = useMemo(
    () => COLUMNS.filter((c) => !c.optional || visibleOptional.has(c.key)),
    [visibleOptional],
  );

  const sortedRows = useMemo(() => {
    const col = COLUMNS.find((c) => c.key === sortKey);
    const valueOf = col?.sortValue;
    const copy = [...sourceRows];
    copy.sort((a, b) => {
      const va = valueOf ? valueOf(a) : null;
      const vb = valueOf ? valueOf(b) : null;
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      let cmp: number;
      if (typeof va === "number" && typeof vb === "number") cmp = va - vb;
      else cmp = String(va).localeCompare(String(vb));
      return sortDir === "asc" ? cmp : -cmp;
    });
    return copy;
  }, [sourceRows, sortKey, sortDir]);

  const pagedRows = sortedRows.slice(page * pageSize, page * pageSize + pageSize);

  const toggleSort = (key: string) => {
    const col = COLUMNS.find((c) => c.key === key);
    if (!col?.sortable) return;
    if (sortKey === key) setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    else {
      setSortKey(key);
      setSortDir("desc");
    }
  };

  const toggleColumn = (key: string) => {
    setVisibleOptional((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const conditionCount = countQueryConditions(query);

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-accent/30 bg-accent/10">
              <Crosshair className="h-5 w-5 text-accent" />
            </span>
            <h1 className="text-xl font-bold tracking-tight text-ink sm:text-2xl">Scalper Mode</h1>
          </div>
          <p className="mt-1.5 max-w-2xl text-xs leading-5 text-muted sm:text-sm">
            Advanced intraday screener with visual AND/OR logic, explainable scores, alerts and pinned watchlists.
            Indicators use closed candles only. Research workspace — no trading or order placement.
          </p>
        </div>
        {config && (
          <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
            <span className={cn("inline-flex items-center gap-1 rounded-md border px-2 py-1 font-semibold",
              config.angelone.configured ? "border-bull/30 bg-bull/10 text-bull" : "border-warn/30 bg-warn/10 text-warn")}>
              <ShieldCheck className="h-3 w-3" />
              Angel One {config.angelone?.configured ? (config.angelone.stream_enabled ? "REST + WS" : "REST") : "not configured"}
            </span>
            <span className="rounded-md border border-line bg-panel2 px-2 py-1 text-muted">
              Fundamentals: {config.fundamental_presets?.length ?? 0} presets · operator dataset
            </span>
          </div>
        )}
      </div>

      <SegmentedTabs
        options={[
          { value: "screener", label: "Screener" },
          { value: "watchlists", label: "Watchlists" },
          { value: "alerts", label: "Alerts" },
          { value: "saved", label: "Saved strategies" },
        ]}
        value={tab}
        onChange={(v) => setTab(v as Tab)}
      />

      {tab === "watchlists" && <WatchlistsTab onOpen={(id, ticker) => setDetail({ id, ticker })} />}
      {tab === "alerts" && <AlertsTab />}
      {tab === "saved" && (
        <SavedScreensTab
          screens={screens}
          loading={screensLoading}
          currentQuery={query}
          onReload={(s) => {
            setQuery(s.query);
            setUniverse(s.universe);
            setTimeframe(s.timeframe);
            setTab("screener");
            toast.info("Strategy loaded", s.name);
          }}
          onChanged={() => void loadScreens()}
        />
      )}

      {tab === "screener" && (
        <>
        <ScalperOverviewBar />
        <div className="grid items-start gap-4 xl:grid-cols-[400px_minmax(0,1fr)]">
          {/* Query panel */}
          <div className="space-y-3 xl:sticky xl:top-20">
            <div className="panel space-y-3 p-4">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-sm font-bold text-ink">
                  <Filter className="h-4 w-4 text-accent" /> Query builder
                </h2>
                <span className="text-[10px] text-muted">{conditionCount} condition{conditionCount === 1 ? "" : "s"}</span>
              </div>

              {config && (
                <div className="space-y-2">
                  <p className="text-[10px] font-bold uppercase tracking-wider text-muted">Fundamental presets</p>
                  <div className="flex flex-wrap gap-1.5">
                    {config.fundamental_presets?.map((p) => (
                      <button
                        key={p.key}
                        type="button"
                        title={p.description}
                        onClick={() => applyPreset(p.query)}
                        className="rounded-full border border-line bg-panel2 px-2.5 py-1 text-[10px] font-semibold text-muted transition-colors hover:border-accent/40 hover:text-accent focus-ring"
                      >
                        {p.name}
                      </button>
                    ))}
                  </div>
                  <p className="pt-1 text-[10px] font-bold uppercase tracking-wider text-muted">Strategies</p>
                  <div className="flex flex-wrap gap-1.5">
                    {config.preset_strategies?.map((p) => (
                      <button
                        key={p.key}
                        type="button"
                        title={p.description}
                        onClick={() => applyPreset(p.query)}
                        className="rounded-full border border-accent/30 bg-accent/10 px-2.5 py-1 text-[10px] font-semibold text-accent transition-colors hover:bg-accent/20 focus-ring"
                      >
                        {p.name}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {config ? (
                <QueryBuilder value={query} onChange={setQuery} config={config} />
              ) : (
                <Skeleton className="h-64 w-full" />
              )}

              <div className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Exchange</span>
                  <select value={universe} onChange={(e) => setUniverse(e.target.value)} className="h-9 w-full rounded-lg border border-line bg-panel2 px-2 text-xs text-ink focus-ring">
                    <option value="nse">NSE</option>
                    <option value="bse">BSE</option>
                    <option value="both">NSE + BSE</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Timeframe</span>
                  <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)} className="h-9 w-full rounded-lg border border-line bg-panel2 px-2 text-xs text-ink focus-ring">
                    {(config?.timeframes ?? ["1m", "3m", "5m", "15m", "30m", "1h", "1d"]).map((tf) => (
                      <option key={tf} value={tf}>{tf}</option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Scan cap (rate limits)</span>
                  <Input type="number" min={1} max={100} value={maxInstruments} onChange={(e) => setMaxInstruments(Number(e.target.value))} />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Search</span>
                  <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Symbol / name" />
                </label>
              </div>
              <label className="block">
                <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Restrict to watchlist (optional)</span>
                <select value={scopeWatchlist} onChange={(e) => setScopeWatchlist(e.target.value)} className="h-9 w-full rounded-lg border border-line bg-panel2 px-2 text-xs text-ink focus-ring">
                  <option value="">Entire universe</option>
                  {watchlists.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
                </select>
              </label>

              <Button onClick={() => void runScreen()} disabled={running || !config} className="w-full gap-2">
                {running ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                {running ? "Scanning real market data…" : "Run screen"}
              </Button>
              <p className="flex items-start gap-1.5 text-[10px] leading-4 text-muted">
                <Info className="mt-0.5 h-3 w-3 shrink-0" />
                Missing fundamentals/indicators are N/A and never pass a filter. Scans are capped to respect Angel One quote/candle rate limits.
              </p>
            </div>
          </div>

          {/* Results */}
          <div className="space-y-3">
            {error && <ErrorState message={error} onRetry={() => void runScreen()} />}
            {!error && !running && rows.length === 0 && allRows.length === 0 && (
              <div className="panel">
                <EmptyState
                  title="Run your first screen"
                  description="Pick a preset or build conditions, then run. Results include explainable scores, per-condition pass/fail and data freshness labels."
                />
              </div>
            )}
            {running && (
              <div className="space-y-2">
                {Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-12 w-full rounded-lg" />)}
              </div>
            )}
            {!running && (rows.length > 0 || allRows.length > 0) && (
              <>
                <div className="panel flex flex-wrap items-center gap-2 px-3.5 py-2.5">
                  <SegmentedTabs
                    options={[
                      { value: "matched", label: `Matched (${rows.length})` },
                      { value: "all", label: `All scanned (${allRows.length})` },
                    ]}
                    value={showAll ? "all" : "matched"}
                    onChange={(v) => { setShowAll(v === "all"); setPage(0); }}
                  />
                  {meta && (
                    <span className="text-[11px] text-muted">
                      {meta.matched} matched · {meta.evaluated} evaluated · universe {meta.universe}
                    </span>
                  )}
                  <div className="relative ml-auto">
                    <Button variant="outline" size="sm" onClick={() => setColumnsOpen((v) => !v)}>
                      <Settings2 className="h-3.5 w-3.5" /> Columns
                    </Button>
                    {columnsOpen && (
                      <div className="absolute right-0 z-30 mt-1.5 w-52 rounded-xl border border-line bg-panel p-2 shadow-panel">
                        <p className="px-1.5 py-1 text-[10px] font-bold uppercase tracking-wider text-muted">Optional columns</p>
                        {OPTIONAL_KEYS.map((key) => {
                          const col = COLUMNS.find((c) => c.key === key)!;
                          const active = visibleOptional.has(key);
                          return (
                            <label key={key} className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1.5 text-xs text-ink hover:bg-white/5">
                              <input type="checkbox" checked={active} onChange={() => toggleColumn(key)} className="h-3.5 w-3.5 accent-[#4f8cff]" />
                              {col.label}
                            </label>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
                {meta?.error && <p className="rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-[11px] text-warn">Provider note: {meta.error}</p>}

                <div className="panel overflow-x-auto">
                  <table className="w-full min-w-[900px] text-left text-xs">
                    <thead>
                      <tr className="border-b border-line text-[10px] uppercase tracking-wider text-muted">
                        <th className="w-7 px-2 py-2.5" />
                        {visibleColumns.map((col) => (
                          <th key={col.key} className={cn("whitespace-nowrap px-3 py-2.5 font-semibold", col.key !== "ticker" && "text-right")}>
                            {col.sortable ? (
                              <button type="button" onClick={() => toggleSort(col.key)} className={cn("inline-flex items-center gap-1 hover:text-ink focus-ring rounded", sortKey === col.key && "text-accent")}>
                                {col.label}
                                <ChevronDown className={cn("h-3 w-3 transition-transform", sortKey === col.key && sortDir === "asc" && "rotate-180")} />
                              </button>
                            ) : col.label}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {pagedRows.map((row) => {
                        const isOpen = expanded === row.instrument_id;
                        return (
                          <Fragment key={row.instrument_id}>
                            <tr className={cn("border-b border-line/40 transition-colors hover:bg-white/[0.03]", isOpen && "bg-accent/[0.04]")}>
                              <td className="px-2 py-2">
                                <button type="button" aria-label="Toggle condition details" onClick={() => setExpanded(isOpen ? null : row.instrument_id)} className="rounded p-1 text-muted hover:text-accent focus-ring">
                                  {isOpen ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                                </button>
                              </td>
                              {visibleColumns.map((col) => (
                                <td key={col.key} className={cn("whitespace-nowrap px-3 py-2.5", col.key !== "ticker" && "text-right")}>
                                  {col.key === "ticker" ? (
                                    <button type="button" onClick={() => setDetail({ id: row.instrument_id, ticker: row.ticker })} className="text-left focus-ring rounded">
                                      {col.render(row)}
                                    </button>
                                  ) : (
                                    col.render(row)
                                  )}
                                </td>
                              ))}
                            </tr>
                            {isOpen && (
                              <tr key={`${row.instrument_id}-conditions`} className="border-b border-line/60 bg-bg/40">
                                <td />
                                <td colSpan={visibleColumns.length} className="px-3 py-3">
                                  <div className="grid gap-1.5 md:grid-cols-2">
                                    {row.conditions.map((c, i) => (
                                      <div key={i} className="flex items-start gap-2 rounded-lg border border-line/60 bg-panel2/60 px-2.5 py-1.5">
                                        <span className={cn("mt-0.5 h-2 w-2 shrink-0 rounded-full",
                                          c.status === "pass" ? "bg-bull" : c.status === "fail" ? "bg-bear" : c.status === "stale" ? "bg-warn" : "bg-muted")} />
                                        <div className="min-w-0">
                                          <p className="text-[11px] font-semibold text-ink">
                                            {c.label} <span className="font-normal text-muted">({c.op})</span>
                                          </p>
                                          <p className="text-[10px] leading-4 text-muted">
                                            {c.status === "pass" ? "Pass" : c.status === "fail" ? "Fail" : c.status === "stale" ? "Withheld (stale)" : "Missing data"}
                                            {c.observed != null ? ` · observed ${typeof c.observed === "number" ? formatNumber(c.observed, 2) : String(c.observed)}` : ""}
                                          </p>
                                        </div>
                                      </div>
                                    ))}
                                  </div>
                                  <div className="mt-2 flex justify-end">
                                    <Button size="sm" variant="secondary" onClick={() => setDetail({ id: row.instrument_id, ticker: row.ticker })}>
                                      Open chart &amp; score
                                    </Button>
                                  </div>
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {sortedRows.length > pageSize && (
                  <div className="panel overflow-hidden">
                    <Pagination total={sortedRows.length} limit={pageSize} offset={page * pageSize} onChange={(o) => setPage(Math.floor(o / pageSize))} />
                  </div>
                )}
              </>
            )}
          </div>
        </div>
        </>
      )}

      <ScalperDetailModal
        instrumentId={detail?.id ?? null}
        ticker={detail?.ticker}
        onClose={() => setDetail(null)}
        onAlertCreated={() => toast.success("Alert saved", "Find it under the Alerts tab.")}
      />
    </div>
  );
}

interface ScalperOverviewData {
  market_status?: { state: string; is_open: boolean; local_time: string };
  breadth?: {
    evaluated: number; advancing: number; declining: number; unchanged: number;
    unavailable: number; data_status: string; note: string;
  };
  top_gainers?: { ticker: string; pct_change: number | null; data_status: string }[];
  top_losers?: { ticker: string; pct_change: number | null; data_status: string }[];
  error?: string | null;
}

function ScalperOverviewBar() {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<ScalperOverviewData | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData((await scalperApi.overview()) as unknown as ScalperOverviewData);
    } catch (err) {
      setError(describeError(err, { area: "scalper" }).message);
    } finally {
      setLoading(false);
    }
  }, []);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && !data && !loading) void load();
  };

  const b = data?.breadth;
  return (
    <div className="panel overflow-hidden">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition-colors hover:bg-white/[0.03] focus-ring"
      >
        <Activity className="h-4 w-4 shrink-0 text-accent" />
        <span className="text-xs font-bold text-ink">Market overview</span>
        {data?.market_status && (
          <span className={cn(
            "rounded-md border px-1.5 py-0.5 text-[10px] font-bold",
            data.market_status.is_open ? "border-bull/40 bg-bull/10 text-bull" : "border-line bg-white/5 text-muted",
          )}>
            {(data.market_status.state ?? "").replaceAll("_", " ")}
          </span>
        )}
        {b && (
          <span className="hidden text-[11px] text-muted sm:inline">
            {b.advancing} up · {b.declining} down · {b.unchanged} flat · {b.unavailable} N/A (sample {b.evaluated})
          </span>
        )}
        <ChevronDown className={cn("ml-auto h-4 w-4 text-muted transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div className="border-t border-line/70 px-4 py-3">
          {loading && <Skeleton className="h-16 w-full" />}
          {error && <p className="text-[11px] text-warn">{error}</p>}
          {data && !loading && (
            <div className="grid gap-3 md:grid-cols-3">
              <div className="flex flex-wrap gap-1.5">
                {[
                  ["Advancing", b?.advancing ?? 0, "text-bull border-bull/30 bg-bull/10"],
                  ["Declining", b?.declining ?? 0, "text-bear border-bear/30 bg-bear/10"],
                  ["Unchanged", b?.unchanged ?? 0, "text-muted border-line bg-white/5"],
                  ["Unavailable", b?.unavailable ?? 0, "text-warn border-warn/30 bg-warn/10"],
                ].map(([label, value, cls]) => (
                  <span key={label as string} className={cn("rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold", cls as string)}>
                    {label}: {value as number}
                  </span>
                ))}
                <p className="w-full text-[10px] leading-4 text-muted">{b?.note}</p>
              </div>
              <div>
                <p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-bull">Top gainers</p>
                {(data.top_gainers ?? []).length === 0 && <p className="text-[11px] text-muted">No live sample data.</p>}
                {data.top_gainers?.slice(0, 4).map((g) => (
                  <div key={g.ticker} className="flex items-center justify-between py-0.5 text-[11px]">
                    <span className="font-bold text-ink">{g.ticker}</span>
                    <span className="mono text-bull">{g.pct_change != null ? `+${g.pct_change.toFixed(2)}%` : "N/A"}</span>
                  </div>
                ))}
              </div>
              <div>
                <p className="mb-1 text-[10px] font-bold uppercase tracking-wider text-bear">Top losers</p>
                {(data.top_losers ?? []).length === 0 && <p className="text-[11px] text-muted">No live sample data.</p>}
                {data.top_losers?.slice(0, 4).map((g) => (
                  <div key={g.ticker} className="flex items-center justify-between py-0.5 text-[11px]">
                    <span className="font-bold text-ink">{g.ticker}</span>
                    <span className="mono text-bear">{g.pct_change != null ? `${g.pct_change.toFixed(2)}%` : "N/A"}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
