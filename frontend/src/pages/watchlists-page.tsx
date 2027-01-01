import { Plus, Star, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { PageHeader } from "@/components/common/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { api, buildQuery } from "@/lib/api";
import type { Instrument, Watchlist } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";
import { useToast } from "@/components/feedback/toast";
import { useConfirm } from "@/components/feedback/modal";
import { describeError } from "@/lib/errors";

export default function WatchlistsPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const [newName, setNewName] = useState("");
  const [selections, setSelections] = useState<Record<string, string>>({});
  const [instrumentQuery, setInstrumentQuery] = useState("");
  const [debouncedInstrumentQuery, setDebouncedInstrumentQuery] = useState("");
  const [exchangeFilter, setExchangeFilter] = useState("");
  const [countryFilter, setCountryFilter] = useState("");
  const [sectorFilter, setSectorFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const { data: watchlists, loading, error: loadError, refetch } = useApi(
    () => api.get<Watchlist[]>("/watchlists"),
    [],
  );
  const { data: filterOptions } = useApi(
    () => api.get<{ countries: string[]; sectors: string[]; exchanges: string[] }>("/instrument-filters"),
    [],
  );
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedInstrumentQuery(instrumentQuery), 250);
    return () => window.clearTimeout(timer);
  }, [instrumentQuery]);
  const { data: instruments } = useApi(
    () => api.get<Instrument[]>(`/instruments${buildQuery({
      q: debouncedInstrumentQuery || undefined,
      exchange: exchangeFilter || undefined,
      country: countryFilter || undefined,
      sector: sectorFilter || undefined,
      limit: 100,
    })}`),
    [debouncedInstrumentQuery, exchangeFilter, countryFilter, sectorFilter],
  );

  const run = async (fn: () => Promise<unknown>, successMessage?: string) => {
    setBusy(true);
    try {
      await fn();
      if (successMessage) toast.success(successMessage);
      await refetch();
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      // The originating button stays available, so the user can safely retry.
      toast.error(d.title, d.message, { dedupeKey: `watchlist-action:${d.code}` });
    } finally {
      setBusy(false);
    }
  };

  const deleteWatchlist = async (watchlist: Watchlist) => {
    const ok = await confirm.confirm({
      title: `Delete watchlist “${watchlist.name}”?`,
      description:
        "This permanently removes the watchlist and its saved stock selections. The stocks themselves and their market data are not deleted. This cannot be undone.",
      confirmLabel: "Delete watchlist",
      tone: "danger",
    });
    if (!ok) return;
    await run(() => api.delete(`/watchlists/${watchlist.id}`), "Watchlist deleted successfully.");
  };

  const removeItem = async (watchlist: Watchlist, itemId: string, ticker?: string) => {
    await run(
      () => api.delete(`/watchlists/${watchlist.id}/items/${itemId}`),
      `${ticker ?? "Stock"} removed from ${watchlist.name}.`,
    );
  };

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Personal filters"
        title="Watchlists"
        description="Watchlists are an extra filter on top of whole-market monitoring - never the limit of what the system can discover."
      />

      <Card className="p-3">
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (!newName.trim()) return;
            const name = newName.trim();
            void run(async () => {
              await api.post("/watchlists", { name });
              setNewName("");
            }, `Watchlist “${name}” created.`);
          }}
        >
          <Input
            aria-label="New watchlist name"
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            placeholder="New watchlist name"
            className="max-w-xs"
          />
          <Button type="submit" disabled={busy || !newName.trim()}>
            <Plus className="h-3.5 w-3.5" /> Create watchlist
          </Button>
        </form>
      </Card>

      <Card className="grid gap-2 p-3 sm:grid-cols-2 xl:grid-cols-4">
        <Input
          value={instrumentQuery}
          onChange={(event) => setInstrumentQuery(event.target.value)}
          placeholder="Search ticker or company"
          aria-label="Search instruments to add"
        />
        <Select value={exchangeFilter} onChange={(event) => setExchangeFilter(event.target.value)} aria-label="Filter by exchange">
          <option value="">All exchanges</option>
          {(filterOptions?.exchanges ?? []).map((exchange) => <option key={exchange} value={exchange}>{exchange}</option>)}
        </Select>
        <Select value={countryFilter} onChange={(event) => setCountryFilter(event.target.value)} aria-label="Filter by country">
          <option value="">All countries</option>
          {(filterOptions?.countries ?? []).map((country) => <option key={country} value={country}>{country}</option>)}
        </Select>
        <Select value={sectorFilter} onChange={(event) => setSectorFilter(event.target.value)} aria-label="Filter by sector">
          <option value="">All sectors</option>
          {(filterOptions?.sectors ?? []).map((sector) => <option key={sector} value={sector}>{sector}</option>)}
        </Select>
      </Card>

      {loadError ? (
        <ErrorState message={loadError} onRetry={refetch} />
      ) : loading ? (
        <div className="grid gap-3 md:grid-cols-2">
          {Array.from({ length: 2 }).map((_, i) => <Skeleton key={i} className="h-48" />)}
        </div>
      ) : !watchlists || watchlists.length === 0 ? (
        <Card>
          <EmptyState title="No watchlists yet" description="Create one above to group instruments you follow closely." icon={<Star className="h-5 w-5" />} />
        </Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {watchlists.map((watchlist) => (
            <Card key={watchlist.id}>
              <CardHeader className="flex-row items-start justify-between">
                <div>
                  <CardTitle className="flex items-center gap-2">
                    {watchlist.name}
                    {watchlist.is_default ? <Badge variant="info">default</Badge> : null}
                  </CardTitle>
                  {watchlist.description ? <p className="text-[11px] text-muted">{watchlist.description}</p> : null}
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`Delete ${watchlist.name}`}
                  disabled={busy}
                  onClick={() => void deleteWatchlist(watchlist)}
                >
                  <Trash2 className="h-3.5 w-3.5 text-muted hover:text-bear" />
                </Button>
              </CardHeader>
              <CardContent className="space-y-3">
                {watchlist.items.length === 0 ? (
                  <p className="text-xs text-muted">No instruments yet.</p>
                ) : (
                  <ul className="divide-y divide-line/50">
                    {watchlist.items.map((item) => (
                      <li key={item.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5">
                        <div className="min-w-0 flex-1">
                          <Link to={`/stocks/${item.instrument_id}`} className="block min-h-11 rounded-md py-1 hover:text-accent">
                            <span className="mono text-xs font-medium">{item.ticker ?? item.instrument_id.slice(0, 8)}</span>
                            <span className="ml-2 text-[11px] text-muted">{item.company_name}</span>
                            <span className="ml-2 text-[10px] text-muted">{item.exchange ?? ""} · {item.country ?? "country unavailable"} · {item.sector ?? "sector unavailable"}</span>
                          </Link>
                          <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                            {item.latest_price != null ? <span className="mono font-medium">{item.price_currency ?? ""} {item.latest_price}</span> : <span className="text-muted">No stored price</span>}
                            {item.price_at ? <Badge variant={item.price_is_stale ? "warn" : "outline"}>{item.price_is_stale ? "stale" : "stored"} · {formatDateTime(item.price_at)}</Badge> : null}
                            {item.price_source ? <span className="text-muted">source {item.price_source}</span> : null}
                            {item.price_is_synthetic ? <Badge variant="demo">demo price</Badge> : null}
                          </div>
                          {item.recent_events?.length ? (
                            <div className="mt-1.5 space-y-0.5">
                              <p className="text-[9px] font-semibold uppercase tracking-wide text-muted">Recent linked events</p>
                              {item.recent_events.slice(0, 2).map((event) => <Link key={event.id} to={`/events/${event.id}`} className="block truncate text-[10px] text-accent hover:underline">{event.headline}</Link>)}
                            </div>
                          ) : null}
                          {item.recent_predictions?.length ? (
                            <div className="mt-1 flex flex-wrap gap-1.5">
                              {item.recent_predictions.slice(0, 2).map((prediction) => <Link key={prediction.id} to={`/predictions/${prediction.id}`}><Badge variant="outline">{prediction.direction} · {prediction.status}</Badge></Link>)}
                            </div>
                          ) : null}
                        </div>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-11 w-11 shrink-0"
                          aria-label={`Remove ${item.ticker ?? item.company_name} from ${watchlist.name}`}
                          disabled={busy}
                          onClick={() => void removeItem(watchlist, item.id, item.ticker ?? undefined)}
                        >
                          <X className="h-4 w-4" />
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
                <div className="flex gap-2">
                  <Select
                    value={selections[watchlist.id] ?? ""}
                    onChange={(event) =>
                      setSelections((prev) => ({ ...prev, [watchlist.id]: event.target.value }))
                    }
                    className="h-8 text-xs"
                    aria-label="Instrument to add"
                  >
                    <option value="">Add instrument…</option>
                    {(instruments ?? []).map((instrument) => (
                      <option key={instrument.id} value={instrument.id}>
                        {instrument.ticker} · {instrument.name}
                      </option>
                    ))}
                  </Select>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={busy || !selections[watchlist.id]}
                    onClick={() =>
                      void run(async () => {
                        await api.post(`/watchlists/${watchlist.id}/items`, {
                          instrument_id: selections[watchlist.id],
                        });
                        setSelections((prev) => ({ ...prev, [watchlist.id]: "" }));
                      }, "Stock added to watchlist.")
                    }
                  >
                    Add
                  </Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
