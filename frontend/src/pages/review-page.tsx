import { ClipboardCheck, History, ShieldQuestion } from "lucide-react";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { StatusBadge } from "@/components/common/domain-badges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label, Select } from "@/components/ui/input";
import { SegmentedTabs } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { ApiError, api, buildQuery } from "@/lib/api";
import type { Instrument, ReviewAction, ReviewQueueItem } from "@/lib/types";
import { formatDateTime, formatPercent, titleCase } from "@/lib/utils";

const MAPPING_CLASSES = ["DIRECT", "INDIRECT", "SECTOR_LEVEL", "MARKET_WIDE", "UNVERIFIED"];

export default function ReviewPage() {
  const [filter, setFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [decision, setDecision] = useState("CONFIRM");
  const [reason, setReason] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [correctedClass, setCorrectedClass] = useState("");
  const [correctedInstrument, setCorrectedInstrument] = useState("");
  const [correctedRole, setCorrectedRole] = useState("");
  const [correctedCategory, setCorrectedCategory] = useState("");
  const [correctedSentiment, setCorrectedSentiment] = useState("");
  const [correctedReliability, setCorrectedReliability] = useState("");
  const [correctedResolution, setCorrectedResolution] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: queue, loading, error, refetch } = useApi(
    () => api.get<ReviewQueueItem[]>(`/review/queue${buildQuery({ item_type: filter || undefined, limit: 100 })}`),
    [filter],
  );
  const { data: instruments } = useApi(() => api.get<Instrument[]>("/instruments?limit=300"), []);

  const selected = queue?.find((item) => item.item_id === selectedId) ?? queue?.[0] ?? null;

  const { data: history, refetch: refetchHistory } = useApi(
    () =>
      selected
        ? api.get<ReviewAction[]>(`/review/actions/${selected.item_type}/${selected.item_id}`)
        : Promise.resolve([]),
    [selected?.item_type, selected?.item_id],
  );

  useEffect(() => {
    setDecision("CONFIRM");
    setReason("");
    setCorrectedClass("");
    setCorrectedInstrument("");
    setCorrectedRole("");
    setCorrectedCategory("");
    setCorrectedSentiment("");
    setCorrectedReliability("");
    setCorrectedResolution("");
    setActionError(null);
    setMessage(null);
  }, [selected?.item_id]);

  const submit = async () => {
    if (!selected) return;
    setBusy(true);
    setActionError(null);
    setMessage(null);
    const corrected: Record<string, unknown> = {};
    if (decision === "CORRECT") {
      if (selected.item_type === "mapping") {
        if (correctedClass) corrected.mapping_class = correctedClass;
        if (correctedInstrument) corrected.instrument_id = correctedInstrument;
        if (correctedRole) corrected.role = correctedRole;
      } else if (selected.item_type === "event_classification") {
        if (correctedCategory) corrected.event_category = correctedCategory;
        if (correctedSentiment) corrected.sentiment = correctedSentiment;
      } else if (selected.item_type === "source_quality") {
        if (correctedReliability) corrected.reliability_level = correctedReliability;
      } else if (selected.item_type === "entity_mention") {
        if (correctedResolution) corrected.resolution_state = correctedResolution;
        if (correctedInstrument) corrected.resolved_instrument_id = correctedInstrument;
      }
    }
    try {
      await api.post("/review/actions", {
        item_type: selected.item_type,
        item_id: selected.item_id,
        decision,
        corrected_value: corrected,
        reason,
        reviewer,
      });
      setMessage("Review recorded. The original extracted values are preserved in the audit history.");
      setReason("");
      refetch();
      refetchHistory();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-96 lg:col-span-2" />
          <Skeleton className="h-96" />
        </div>
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Human in the loop"
        title="Review Queue"
        description="Unverified mappings, low-confidence events and questionable sources. Decisions are append-only: original values are captured server-side and never overwritten."
      />

      {message ? <div className="rounded-lg border border-bull/20 bg-bull/5 px-3.5 py-2 text-xs text-bull">{message}</div> : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="flex flex-wrap items-center gap-2">
        <SegmentedTabs
          value={filter}
          onChange={(value) => { setFilter(value); setSelectedId(null); }}
          options={[
            { value: "", label: "All", count: queue?.length ?? 0 },
            { value: "mapping", label: "Mappings" },
            { value: "event_classification", label: "Event classification" },
            { value: "source_quality", label: "Source quality" },
            { value: "entity_mention", label: "Entity mentions" },
          ]}
        />
        <Badge variant="outline" className="ml-auto">
          <ShieldQuestion className="h-3 w-3" /> no source record is modified by a review
        </Badge>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Section title="Open items" description="Derived live from the database." className="xl:col-span-2">
          {!queue || queue.length === 0 ? (
            <EmptyState
              title="Nothing needs review"
              description="Unverified mappings, low-confidence events and grade-D sources appear here automatically."
              icon={<ClipboardCheck className="h-5 w-5" />}
            />
          ) : (
            <ul className="divide-y divide-line/50">
              {queue.map((item) => (
                <li key={`${item.item_type}-${item.item_id}`}>
                  <button
                    type="button"
                    onClick={() => setSelectedId(item.item_id)}
                    className={`focus-ring flex w-full flex-col gap-1 px-4 py-3 text-left transition-colors hover:bg-white/[0.02] ${
                      selected?.item_id === item.item_id ? "bg-accent/5" : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant={item.item_type === "mapping" ? "info" : item.item_type === "source_quality" ? "warn" : "outline"}>
                        {titleCase(item.item_type)}
                      </Badge>
                      {item.mapping_class ? <Badge variant={item.mapping_class === "UNVERIFIED" ? "warn" : "bull"}>{item.mapping_class}</Badge> : null}
                      {item.confidence != null ? <span className="text-[10px] text-muted">confidence {formatPercent(item.confidence, 0)}</span> : null}
                      {item.latest_action ? <Badge variant="outline">last: {item.latest_action.decision}</Badge> : null}
                    </div>
                    <p className="line-clamp-1 text-xs font-medium">{item.title}</p>
                    <p className="line-clamp-1 text-[10px] text-muted">{item.subtitle} · {item.reason}</p>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Section>

        <div className="space-y-4">
          <Section title="Decision" description={selected ? `${titleCase(selected.item_type)} · ${selected.item_id.slice(0, 8)}` : "Select an item"}>
            {!selected ? (
              <EmptyState title="No item selected" />
            ) : (
              <div className="space-y-3 px-4 py-3">
                <div className="rounded-lg border border-line bg-panel2 px-2.5 py-2 text-[10px] leading-4 text-muted">
                  <p className="font-medium text-ink">Current value</p>
                  <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap">{JSON.stringify(selected.current_value, null, 2)}</pre>
                </div>
                <div>
                  <Label htmlFor="decision">Decision</Label>
                  <Select id="decision" value={decision} onChange={(e) => setDecision(e.target.value)} className="mt-1">
                    <option value="CONFIRM">CONFIRM - mapping is correct</option>
                    <option value="CORRECT">CORRECT - provide a correction</option>
                    <option value="REJECT">REJECT - mapping is wrong</option>
                  </Select>
                </div>

                {decision === "CORRECT" && selected.item_type === "mapping" ? (
                  <div className="grid gap-2">
                    <div>
                      <Label htmlFor="corrected-class">Corrected mapping class</Label>
                      <Select id="corrected-class" value={correctedClass} onChange={(e) => setCorrectedClass(e.target.value)} className="mt-1">
                        <option value="">Keep current</option>
                        {MAPPING_CLASSES.map((value) => <option key={value} value={value}>{value}</option>)}
                      </Select>
                    </div>
                    <div>
                      <Label htmlFor="corrected-instrument">Corrected instrument</Label>
                      <Select id="corrected-instrument" value={correctedInstrument} onChange={(e) => setCorrectedInstrument(e.target.value)} className="mt-1">
                        <option value="">Keep current</option>
                        {(instruments ?? []).map((instrument) => (
                          <option key={instrument.id} value={instrument.id}>{instrument.ticker} · {instrument.name}</option>
                        ))}
                      </Select>
                    </div>
                    <div>
                      <Label htmlFor="corrected-role">Corrected role</Label>
                      <Input id="corrected-role" value={correctedRole} onChange={(e) => setCorrectedRole(e.target.value)} placeholder="subject / supplier / competitor…" className="mt-1" />
                    </div>
                  </div>
                ) : null}

                {decision === "CORRECT" && selected.item_type === "event_classification" ? (
                  <div className="grid gap-2">
                    <div>
                      <Label htmlFor="corrected-category">Corrected category</Label>
                      <Input id="corrected-category" value={correctedCategory} onChange={(e) => setCorrectedCategory(e.target.value)} placeholder="e.g. earnings_surprise" className="mt-1" />
                    </div>
                    <div>
                      <Label htmlFor="corrected-sentiment">Corrected sentiment</Label>
                      <Select id="corrected-sentiment" value={correctedSentiment} onChange={(e) => setCorrectedSentiment(e.target.value)} className="mt-1">
                        <option value="">Keep current</option>
                        {["positive", "negative", "neutral", "mixed"].map((value) => <option key={value} value={value}>{value}</option>)}
                      </Select>
                    </div>
                  </div>
                ) : null}

                {decision === "CORRECT" && selected.item_type === "entity_mention" ? (
                  <div className="grid gap-2">
                    <div>
                      <Label htmlFor="corrected-resolution">Corrected resolution state</Label>
                      <Select id="corrected-resolution" value={correctedResolution} onChange={(e) => setCorrectedResolution(e.target.value)} className="mt-1">
                        <option value="">Keep current</option>
                        {["resolved", "ambiguous", "unresolved"].map((value) => <option key={value} value={value}>{value}</option>)}
                      </Select>
                    </div>
                    <div>
                      <Label htmlFor="corrected-mention-instrument">Resolved instrument (required to mark resolved)</Label>
                      <Select id="corrected-mention-instrument" value={correctedInstrument} onChange={(e) => setCorrectedInstrument(e.target.value)} className="mt-1">
                        <option value="">None chosen</option>
                        {(instruments ?? []).map((instrument) => (
                          <option key={instrument.id} value={instrument.id}>{instrument.ticker} · {instrument.name}</option>
                        ))}
                      </Select>
                    </div>
                    <p className="text-[10px] leading-4 text-muted">
                      The correction is recorded in the audit history only - the original unresolved mention is never rewritten.
                    </p>
                  </div>
                ) : null}

                {decision === "CORRECT" && selected.item_type === "source_quality" ? (
                  <div>
                    <Label htmlFor="corrected-reliability">Corrected reliability</Label>
                    <Select id="corrected-reliability" value={correctedReliability} onChange={(e) => setCorrectedReliability(e.target.value)} className="mt-1">
                      <option value="">Keep current</option>
                      {["A", "B", "C", "D"].map((value) => <option key={value} value={value}>{value}</option>)}
                    </Select>
                  </div>
                ) : null}

                <div>
                  <Label htmlFor="reviewer">Reviewer</Label>
                  <Input id="reviewer" value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name or initials" className="mt-1" />
                </div>
                <div>
                  <Label htmlFor="reason">Reason (required)</Label>
                  <textarea
                    id="reason"
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    rows={3}
                    placeholder="Why is this decision correct? Cite the headline, filing or evidence."
                    className="focus-ring mt-1 w-full rounded-lg border border-line bg-panel2 px-3 py-2 text-xs text-ink placeholder:text-muted/60"
                  />
                </div>
                <Button
                  size="sm"
                  onClick={submit}
                  disabled={busy || !reviewer.trim() || reason.trim().length < 5}
                  className="w-full"
                >
                  {busy ? "Recording…" : "Record decision"}
                </Button>
              </div>
            )}
          </Section>

          <Section title="Audit history" description="Newest first. Immutable.">
            {!selected || !history || history.length === 0 ? (
              <EmptyState title="No review history" icon={<History className="h-5 w-5" />} />
            ) : (
              <ul className="divide-y divide-line/50">
                {history.map((action) => (
                  <li key={action.id} className="px-4 py-2.5 text-[10px]">
                    <div className="flex items-center justify-between gap-2">
                      <Badge variant={action.decision === "REJECT" ? "bear" : action.decision === "CORRECT" ? "warn" : "bull"}>
                        {action.decision}
                      </Badge>
                      <span className="text-muted">{action.reviewer} · {formatDateTime(action.created_at)}</span>
                    </div>
                    <p className="mt-1 text-[10px] leading-4 text-muted">{action.reason}</p>
                    {Object.keys(action.corrected_value).length > 0 ? (
                      <p className="mono mt-0.5 text-[9px] text-warn">→ {JSON.stringify(action.corrected_value)}</p>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}
