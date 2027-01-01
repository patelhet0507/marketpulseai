import { useCallback, useEffect, useState } from "react";
import { Check, Plus, Star } from "lucide-react";
import { Modal } from "@/components/feedback/modal";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/feedback/toast";
import { describeError } from "@/lib/errors";
import { watchlistsApi, type Watchlist } from "@/lib/market-tools";

export function SaveToWatchlistModal({
  open,
  onClose,
  instrumentId,
  ticker,
  scalper = false,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  instrumentId: string | null;
  ticker?: string;
  /** When true, create lists flagged for Scalper Mode. */
  scalper?: boolean;
  onSaved?: (watchlistId: string) => void;
}) {
  const toast = useToast();
  const [lists, setLists] = useState<Watchlist[]>([]);
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [savedIds, setSavedIds] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const rows = await watchlistsApi.list();
      setLists(rows);
    } catch (err) {
      const d = describeError(err, { area: "watchlist" });
      toast.error(d.title, d.message);
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    if (open) {
      setSavedIds(new Set());
      setNewName("");
      void load();
    }
  }, [open, load]);

  const createList = async () => {
    const name = newName.trim();
    if (!name) return;
    setCreating(true);
    try {
      const wl = await watchlistsApi.create({ name, is_scalper: scalper });
      setLists((prev) => [...prev, wl]);
      setNewName("");
      toast.success("Watchlist created", `"${name}" is ready.`);
    } catch (err) {
      const d = describeError(err, { area: "watchlist", action: "create watchlist" });
      toast.error(d.title, d.message);
    } finally {
      setCreating(false);
    }
  };

  const addToList = async (wl: Watchlist) => {
    if (!instrumentId) return;
    setBusyId(wl.id);
    try {
      await watchlistsApi.addItem(wl.id, { instrument_id: instrumentId });
      setSavedIds((prev) => new Set(prev).add(wl.id));
      toast.success("Added to watchlist", `${ticker ?? "Stock"} saved to "${wl.name}".`);
      onSaved?.(wl.id);
    } catch (err) {
      const d = describeError(err, { area: "watchlist", action: "add stock" });
      toast.error(d.title, d.message);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="sm"
      title="Save to watchlist"
      description={ticker ? `Add ${ticker} to one of your lists.` : "Choose a list."}
    >
      <div className="space-y-3">
        <div className="flex gap-2">
          <Input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="New list name, e.g. Intraday Setups"
            maxLength={80}
            onKeyDown={(e) => e.key === "Enter" && void createList()}
            aria-label="New watchlist name"
          />
          <Button onClick={createList} disabled={creating || !newName.trim()} className="shrink-0">
            <Plus className="h-4 w-4" /> Create
          </Button>
        </div>

        {loading ? (
          <div className="space-y-2">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-11 w-full" />
            ))}
          </div>
        ) : lists.length === 0 ? (
          <p className="rounded-lg border border-dashed border-line px-4 py-6 text-center text-xs text-muted">
            No watchlists yet. Create your first list above.
          </p>
        ) : (
          <ul className="max-h-72 space-y-1.5 overflow-y-auto pr-1">
            {lists.map((wl) => {
              const saved = savedIds.has(wl.id);
              return (
                <li key={wl.id}>
                  <button
                    type="button"
                    disabled={busyId === wl.id || saved}
                    onClick={() => void addToList(wl)}
                    className="focus-ring flex w-full items-center gap-3 rounded-lg border border-line/70 bg-bg/40 px-3 py-2.5 text-left transition-colors hover:border-accent/40 hover:bg-accent/5 disabled:cursor-default disabled:opacity-80"
                  >
                    <Star className={`h-4 w-4 shrink-0 ${saved ? "fill-warn text-warn" : "text-muted"}`} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-ink">{wl.name}</span>
                      <span className="text-[10px] text-muted">{wl.items?.length ?? 0} stocks</span>
                    </span>
                    {saved ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-bull">
                        <Check className="h-3.5 w-3.5" /> Added
                      </span>
                    ) : (
                      <span className="text-[11px] font-semibold text-accent">Add</span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Modal>
  );
}
