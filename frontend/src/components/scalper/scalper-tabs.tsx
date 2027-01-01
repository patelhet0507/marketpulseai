import { useCallback, useEffect, useState } from "react";
import {
  Bell,
  BellRing,
  Bookmark,
  Pin,
  PinOff,
  Play,
  Plus,
  Search,
  Star,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { DataStatusBadge, SignalBadge } from "@/components/market/badges";
import { useToast } from "@/components/feedback/toast";
import { useConfirm } from "@/components/feedback/modal";
import { describeError } from "@/lib/errors";
import { cn } from "@/lib/utils";
import {
  scalperApi,
  watchlistsApi,
  formatPrice,
  formatNumber,
  formatDateTime,
  type AlertEvent,
  type SavedScreen,
  type ScalperAlert,
  type Watchlist,
  type QueryNode,
} from "@/lib/market-tools";

// ---------------- Watchlists ----------------

export function WatchlistsTab({ onOpen }: { onOpen: (instrumentId: string, ticker: string) => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [lists, setLists] = useState<Watchlist[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<{ id: string; ticker: string; name: string; exchange: string }[]>([]);
  const [searching, setSearching] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const rows = await scalperApi.watchlists();
      setLists(rows);
      setSelectedId((prev) => prev ?? rows[0]?.id ?? null);
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const selected = lists.find((w) => w.id === selectedId) ?? null;

  const createList = async () => {
    const name = newName.trim();
    if (!name) return;
    setCreating(true);
    try {
      const wl = await watchlistsApi.create({ name, is_scalper: true });
      toast.success("Scalper watchlist created", `"${name}" is ready.`);
      setNewName("");
      await load();
      setSelectedId(wl.id);
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    } finally {
      setCreating(false);
    }
  };

  const searchInstruments = async (q: string) => {
    setQuery(q);
    if (q.trim().length < 2) {
      setResults([]);
      return;
    }
    setSearching(true);
    try {
      setResults(await scalperApi.instruments(q));
    } catch {
      setResults([]);
    } finally {
      setSearching(false);
    }
  };

  const addInstrument = async (instrumentId: string) => {
    if (!selected) return;
    try {
      await watchlistsApi.addItem(selected.id, { instrument_id: instrumentId });
      toast.success("Added to watchlist");
      setQuery("");
      setResults([]);
      await load();
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    }
  };

  const togglePin = async (itemId: string, pinned: boolean) => {
    if (!selected) return;
    try {
      await watchlistsApi.updateItem(selected.id, itemId, { pinned: !pinned });
      await load();
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    }
  };

  const removeItem = async (itemId: string, ticker: string) => {
    if (!selected) return;
    const ok = await confirm.confirm({
      title: `Remove ${ticker}?`,
      description: "This removes the stock from this watchlist only. No market data or other lists are affected.",
      confirmLabel: "Remove",
      tone: "danger",
    });
    if (!ok) return;
    try {
      await watchlistsApi.removeItem(selected.id, itemId);
      toast.success("Removed from watchlist");
      await load();
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    }
  };

  const deleteList = async (wl: Watchlist) => {
    const ok = await confirm.confirm({
      title: `Delete watchlist "${wl.name}"?`,
      description: "This permanently removes the list and its saved selections. This cannot be undone.",
      confirmLabel: "Delete watchlist",
      tone: "danger",
    });
    if (!ok) return;
    try {
      await watchlistsApi.remove(wl.id);
      toast.success("Watchlist deleted");
      setSelectedId(null);
      await load();
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    }
  };

  if (loading) {
    return (
      <div className="grid gap-3 lg:grid-cols-[280px_1fr]">
        <Skeleton className="h-72 rounded-xl" />
        <Skeleton className="h-72 rounded-xl" />
      </div>
    );
  }

  return (
    <div className="grid gap-3 lg:grid-cols-[300px_1fr]">
      <div className="panel flex max-h-[70vh] flex-col p-3">
        <div className="flex gap-1.5">
          <Input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New scalper list…" maxLength={80} />
          <Button size="icon" onClick={createList} disabled={creating || !newName.trim()} aria-label="Create list">
            <Plus className="h-4 w-4" />
          </Button>
        </div>
        <div className="mt-2.5 space-y-1 overflow-y-auto">
          {lists.length === 0 && (
            <p className="px-2 py-6 text-center text-[11px] text-muted">No Scalper watchlists yet. Create one above.</p>
          )}
          {lists.map((wl) => (
            <div
              key={wl.id}
              className={cn(
                "group flex w-full items-center gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors",
                selectedId === wl.id ? "border-accent/40 bg-accent/10" : "border-transparent hover:bg-white/5",
              )}
            >
              <button type="button" className="flex min-w-0 flex-1 items-center gap-2" onClick={() => setSelectedId(wl.id)}>
                <Star className={cn("h-3.5 w-3.5 shrink-0", selectedId === wl.id ? "fill-warn text-warn" : "text-muted")} />
                <span className="min-w-0">
                  <span className="block truncate text-xs font-semibold text-ink">{wl.name}</span>
                  <span className="text-[10px] text-muted">{wl.items?.length ?? 0} stocks</span>
                </span>
              </button>
              <button
                type="button"
                aria-label={`Delete ${wl.name}`}
                onClick={() => void deleteList(wl)}
                className="rounded p-1 text-muted opacity-0 transition-opacity hover:text-bear group-hover:opacity-100 focus:opacity-100"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </div>

      <div className="panel flex min-h-[50vh] flex-col">
        {!selected ? (
          <EmptyState title="Select or create a watchlist" description="Pinned stocks stay at the top. Add stocks from the registered NSE/BSE universe." />
        ) : (
          <>
            <div className="border-b border-line/70 p-3">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
                <Input
                  value={query}
                  onChange={(e) => void searchInstruments(e.target.value)}
                  placeholder="Search registered stocks to add (e.g. RELIANCE)"
                  className="pl-9"
                  aria-label="Search stocks to add"
                />
              </div>
              {query.trim().length >= 2 && (
                <div className="mt-1.5 max-h-44 overflow-y-auto rounded-lg border border-line bg-bg/70">
                  {searching ? (
                    <p className="px-3 py-2 text-[11px] text-muted">Searching…</p>
                  ) : results.length === 0 ? (
                    <p className="px-3 py-2 text-[11px] text-muted">No registered instruments match. Resolve new symbols from the Screener first.</p>
                  ) : (
                    results.map((r) => (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => void addInstrument(r.id)}
                        className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-accent/10"
                      >
                        <Plus className="h-3.5 w-3.5 text-accent" />
                        <span className="font-bold text-ink">{r.ticker}</span>
                        <span className="truncate text-muted">{r.name}</span>
                        <span className="ml-auto text-[10px] text-muted">{r.exchange}</span>
                      </button>
                    ))
                  )}
                </div>
              )}
            </div>
            <div className="flex-1 overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-xs">
                <thead>
                  <tr className="border-b border-line text-[10px] uppercase tracking-wider text-muted">
                    <th className="px-4 py-2.5" />
                    <th className="px-3 py-2.5">Stock</th>
                    <th className="px-3 py-2.5 text-right">LTP</th>
                    <th className="px-3 py-2.5">Signal</th>
                    <th className="px-3 py-2.5">Status</th>
                    <th className="px-3 py-2.5">Updated</th>
                    <th className="px-3 py-2.5" />
                  </tr>
                </thead>
                <tbody>
                  {(selected.items ?? []).length === 0 && (
                    <tr><td colSpan={7}><EmptyState title="List is empty" description="Search above to add your first stock." /></td></tr>
                  )}
                  {(selected.items ?? []).map((item) => (
                    <tr key={item.id} className="border-b border-line/40 last:border-0 hover:bg-white/[0.03]">
                      <td className="px-3 py-2">
                        <button type="button" onClick={() => void togglePin(item.id, !!item.pinned)} aria-label={item.pinned ? "Unpin" : "Pin"} className={cn("rounded p-1 focus-ring", item.pinned ? "text-warn" : "text-muted hover:text-ink")}>
                          {item.pinned ? <Pin className="h-4 w-4 fill-warn/30" /> : <PinOff className="h-4 w-4" />}
                        </button>
                      </td>
                      <td className="px-3 py-2">
                        <button type="button" onClick={() => onOpen(item.instrument_id, item.ticker ?? "")} className="text-left focus-ring rounded">
                          <span className="block font-bold text-ink hover:text-accent">{item.ticker ?? item.instrument_id.slice(0, 8)}</span>
                          <span className="block max-w-[200px] truncate text-[10px] text-muted">{item.name}</span>
                        </button>
                      </td>
                      <td className="mono px-3 py-2 text-right text-ink">{formatPrice(item.values?.ltp ?? null)}</td>
                      <td className="px-3 py-2">
                        {item.score?.label ? <SignalBadge label={item.score.label} tone={item.score.score != null && item.score.score >= 60 ? "bull" : "neutral"} size="sm" /> : <span className="text-muted">N/A</span>}
                      </td>
                      <td className="px-3 py-2">{item.data_status ? <DataStatusBadge status={item.data_status} /> : <span className="text-muted">—</span>}</td>
                      <td className="px-3 py-2 text-[10px] text-muted">{formatDateTime(item.values?.observed_at as string | undefined)}</td>
                      <td className="px-3 py-2 text-right">
                        <button type="button" onClick={() => void removeItem(item.id, item.ticker ?? "stock")} aria-label="Remove" className="rounded p-1.5 text-muted hover:bg-bear/10 hover:text-bear focus-ring">
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

// ---------------- Alerts ----------------

const KIND_LABEL: Record<string, string> = {
  price_above: "Price above",
  price_below: "Price below",
  vwap_cross_up: "VWAP cross up",
  rsi_above: "RSI above",
  rsi_below: "RSI below",
  macd_bullish_cross: "MACD bull cross",
  macd_bearish_cross: "MACD bear cross",
  volume_spike: "Volume spike",
  breakout: "Breakout",
  breakdown: "Breakdown",
  screen_match: "Screen match",
};

export function AlertsTab() {
  const toast = useToast();
  const confirm = useConfirm();
  const [alerts, setAlerts] = useState<ScalperAlert[]>([]);
  const [events, setEvents] = useState<AlertEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [evaluating, setEvaluating] = useState(false);

  const load = useCallback(async () => {
    try {
      const [a, e] = await Promise.all([scalperApi.listAlerts(), scalperApi.alertEvents(30)]);
      setAlerts(a);
      setEvents(e);
    } catch (err) {
      const d = describeError(err, { area: "scalper" });
      toast.error(d.title, d.message);
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const toggle = async (alert: ScalperAlert) => {
    try {
      await scalperApi.updateAlert(alert.id, { enabled: !alert.enabled });
      await load();
    } catch (err) {
      const d = describeError(err, { area: "scalper" });
      toast.error(d.title, d.message);
    }
  };

  const remove = async (alert: ScalperAlert) => {
    const ok = await confirm.confirm({
      title: `Delete alert "${alert.name}"?`,
      description: "Its event history will also be removed. This cannot be undone.",
      confirmLabel: "Delete alert",
      tone: "danger",
    });
    if (!ok) return;
    try {
      await scalperApi.deleteAlert(alert.id);
      toast.success("Alert deleted");
      await load();
    } catch (err) {
      const d = describeError(err, { area: "scalper" });
      toast.error(d.title, d.message);
    }
  };

  const evaluate = async () => {
    setEvaluating(true);
    try {
      const result = await scalperApi.evaluateAlerts();
      const count = Number((result as { triggered_count?: number }).triggered_count ?? 0);
      toast.success("Evaluation complete", count ? `${count} alert(s) fired and queued for Telegram.` : "No alerts fired on the latest available data.");
      await load();
    } catch (err) {
      const d = describeError(err, { area: "scalper" });
      toast.error(d.title, d.message);
    } finally {
      setEvaluating(false);
    }
  };

  if (loading) return <Skeleton className="h-72 w-full rounded-xl" />;

  return (
    <div className="grid gap-3 lg:grid-cols-[1.3fr_1fr]">
      <div className="panel">
        <div className="flex items-center justify-between border-b border-line/70 px-4 py-3">
          <h3 className="flex items-center gap-2 text-sm font-bold text-ink"><Bell className="h-4 w-4 text-warn" /> Alert rules ({alerts.length})</h3>
          <Button size="sm" variant="secondary" onClick={evaluate} disabled={evaluating}>
            <Play className="h-3.5 w-3.5" /> {evaluating ? "Evaluating…" : "Evaluate now"}
          </Button>
        </div>
        {alerts.length === 0 ? (
          <EmptyState title="No alert rules" description="Open a stock in the Screener and use “Create research alert”. Rules are deduplicated and respect cooldown." />
        ) : (
          <ul className="divide-y divide-line/50">
            {alerts.map((a) => (
              <li key={a.id} className="flex items-center gap-3 px-4 py-3">
                <button
                  type="button"
                  role="switch"
                  aria-checked={a.enabled}
                  onClick={() => void toggle(a)}
                  className={cn("relative h-5 w-9 shrink-0 rounded-full transition-colors focus-ring", a.enabled ? "bg-bull/70" : "bg-line")}
                >
                  <span className={cn("absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all", a.enabled ? "left-[18px]" : "left-0.5")} />
                </button>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-semibold text-ink">{a.name}</p>
                  <p className="text-[10px] text-muted">
                    {KIND_LABEL[a.kind] ?? a.kind}
                    {a.params?.value != null ? ` ${String(a.params.value)}` : ""} · {a.severity} · cooldown {a.cooldown_minutes}m · fired {a.trigger_count}×
                  </p>
                </div>
                <button type="button" onClick={() => void remove(a)} aria-label="Delete alert" className="rounded p-1.5 text-muted hover:bg-bear/10 hover:text-bear focus-ring">
                  <Trash2 className="h-4 w-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="panel">
        <div className="flex items-center gap-2 border-b border-line/70 px-4 py-3">
          <BellRing className="h-4 w-4 text-accent" />
          <h3 className="text-sm font-bold text-ink">Recent events</h3>
        </div>
        {events.length === 0 ? (
          <p className="px-4 py-8 text-center text-[11px] text-muted">No triggered alerts yet.</p>
        ) : (
          <ul className="max-h-[60vh] space-y-2 overflow-y-auto p-3">
            {events.map((e) => (
              <li key={e.id} className="rounded-lg border border-line/60 bg-bg/30 px-3 py-2">
                <p className="text-[11px] leading-5 text-ink/90">{e.message}</p>
                <p className="mt-1 flex items-center gap-2 text-[10px] text-muted">
                  <span>{formatDateTime(e.observed_at)}</span>
                  <span className={e.telegram_queued ? "text-bull" : "text-muted"}>
                    {e.telegram_queued ? "Telegram queued" : "Telegram not linked"}
                  </span>
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

// ---------------- Saved screens ----------------

export function SavedScreensTab({
  screens,
  loading,
  currentQuery,
  onReload,
  onChanged,
}: {
  screens: SavedScreen[];
  loading: boolean;
  currentQuery: QueryNode;
  onReload: (screen: SavedScreen) => void;
  onChanged: () => void;
}) {
  const toast = useToast();
  const confirm = useConfirm();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!name.trim()) {
      toast.warning("Name required", "Give this screen a name before saving.");
      return;
    }
    setSaving(true);
    try {
      await scalperApi.createScreen({
        name: name.trim(),
        description: description.trim() || null,
        query: currentQuery,
        universe: "nse",
        timeframe: "5m",
      });
      toast.success("Strategy saved", `"${name.trim()}" is available in Saved strategies.`);
      setName("");
      setDescription("");
      onChanged();
    } catch (err) {
      const d = describeError(err, { area: "scalper", action: "save screen" });
      toast.error(d.title, d.message);
    } finally {
      setSaving(false);
    }
  };

  const remove = async (screen: SavedScreen) => {
    const ok = await confirm.confirm({
      title: `Delete saved screen "${screen.name}"?`,
      confirmLabel: "Delete",
      tone: "danger",
    });
    if (!ok) return;
    try {
      await scalperApi.deleteScreen(screen.id);
      toast.success("Saved screen deleted");
      onChanged();
    } catch (err) {
      const d = describeError(err, { area: "scalper" });
      toast.error(d.title, d.message);
    }
  };

  return (
    <div className="grid gap-3 lg:grid-cols-[340px_1fr]">
      <div className="panel h-fit space-y-2.5 p-4">
        <h3 className="flex items-center gap-2 text-sm font-bold text-ink"><Bookmark className="h-4 w-4 text-accent" /> Save current query</h3>
        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Strategy name" maxLength={128} />
        <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Description (optional)" maxLength={300} />
        <Button onClick={save} disabled={saving} className="w-full">{saving ? "Saving…" : "Save strategy"}</Button>
        <p className="text-[10px] leading-4 text-muted">The query is stored as validated data, never as executable code.</p>
      </div>
      <div className="panel">
        <div className="border-b border-line/70 px-4 py-3">
          <h3 className="text-sm font-bold text-ink">Your saved strategies ({screens.length})</h3>
        </div>
        {loading ? (
          <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-14 w-full" />)}</div>
        ) : screens.length === 0 ? (
          <EmptyState title="No saved strategies" description="Build a query in the Screener tab, then save it here for one-click reuse." />
        ) : (
          <ul className="divide-y divide-line/50">
            {screens.map((s) => (
              <li key={s.id} className="flex items-center gap-3 px-4 py-3">
                <button type="button" onClick={() => onReload(s)} className="min-w-0 flex-1 text-left focus-ring rounded">
                  <p className="truncate text-xs font-bold text-ink hover:text-accent">{s.name}</p>
                  <p className="truncate text-[10px] text-muted">{s.description ?? `${s.universe.toUpperCase()} · ${s.timeframe}`}</p>
                </button>
                <Button size="sm" variant="secondary" onClick={() => onReload(s)}>Load</Button>
                <button type="button" onClick={() => void remove(s)} aria-label="Delete saved screen" className="rounded p-1.5 text-muted hover:bg-bear/10 hover:text-bear focus-ring">
                  <Trash2 className="h-4 w-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
