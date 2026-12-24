import { ArrowLeft, ExternalLink, Play, Sparkles } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EventCard } from "@/components/events/event-card";
import { PredictionCard } from "@/components/predictions/prediction-card";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import { HORIZON_OPTIONS } from "@/lib/constants";
import type { EventClusterDetail, EventDetail, PredictionRunReport } from "@/lib/types";
import { formatDateTime, formatPercent, titleCase } from "@/lib/utils";

const CLUSTER_RELATION_LABELS: Record<string, string> = {
  primary: "lead report",
  duplicate_coverage: "duplicate coverage",
  update: "story update",
  correction: "correction",
  conflicting: "conflicting report",
  unclustered_legacy: "not clustered (legacy)",
};

function clusterVariant(relation?: string | null) {
  if (relation === "conflicting") return "critical" as const;
  if (relation === "correction") return "warn" as const;
  if (relation === "update") return "info" as const;
  if (relation === "primary") return "bull" as const;
  return "outline" as const;
}

interface Relationship {
  id: string;
  from_entity_id: string;
  to_entity_id: string;
  from_instrument_id: string;
  relationship_type: string;
  confidence: number;
  evidence?: string | null;
}

export default function EventDetailPage() {
  const { eventId } = useParams<{ eventId: string }>();
  const [horizon, setHorizon] = useState("3");
  const [predicting, setPredicting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data, loading, error, refetch } = useApi(
    () => api.get<EventDetail>(`/events/${eventId}`),
    [eventId],
  );
  const { data: relationships } = useApi(
    () => api.get<Relationship[]>(`/events/${eventId}/relationships`),
    [eventId],
  );
  const { data: clusterDetail } = useApi(
    () => api.get<EventClusterDetail>(`/events/${eventId}/cluster`),
    [eventId],
  );

  const runPrediction = async () => {
    setPredicting(true);
    setMessage(null);
    setActionError(null);
    try {
      const report = await api.post<PredictionRunReport>(`/events/${eventId}/predict`, {
        horizon_days: Number(horizon),
      });
      const skipped = report.skipped.map((item) => String(item.reason ?? "")).filter(Boolean);
      setMessage(
        `${report.created.length} prediction(s) created.` +
          (skipped.length ? ` Skipped: ${skipped.slice(0, 3).join("; ")}` : "") +
          (report.errors.length ? ` Errors: ${report.errors.slice(0, 2).join("; ")}` : ""),
      );
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setPredicting(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-3/4" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-96 lg:col-span-2" />
          <Skeleton className="h-96" />
        </div>
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;
  if (!data) return <EmptyState title="Event not found" />;

  return (
    <div className="animate-fade-in space-y-4">
      <Link to="/feed" className="inline-flex items-center gap-1 text-[11px] text-muted hover:text-ink">
        <ArrowLeft className="h-3 w-3" /> Back to feed
      </Link>

      <PageHeader
        eyebrow={`${titleCase(data.event_category)} · ${data.country ?? "global"}`}
        title={data.headline}
        description={`${data.source_name ?? "unknown source"} · published ${formatDateTime(data.published_at)} · first seen ${formatDateTime(data.first_seen_at)}`}
        actions={
          <>
            {data.url ? (
              <a href={data.url} target="_blank" rel="noreferrer noopener">
                <Button variant="secondary" size="sm"><ExternalLink className="h-3.5 w-3.5" /> Original source</Button>
              </a>
            ) : null}
            <Select value={horizon} onChange={(e) => setHorizon(e.target.value)} className="h-8 w-auto text-xs" aria-label="Prediction horizon">
              {HORIZON_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
            <Button size="sm" onClick={runPrediction} disabled={predicting}>
              <Play className="h-3.5 w-3.5" /> {predicting ? "Running…" : "Run prediction"}
            </Button>
          </>
        }
      />

      <DataModeBanner mode={data.is_synthetic ? "demo" : "live"} />
      {message ? <div className="rounded-lg border border-accent/20 bg-accent/5 px-3.5 py-2 text-xs text-accent">{message}</div> : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          <Section title="Permitted summary" description="Stored metadata and short summary only - never the full copyrighted article.">
            {data.summary ? (
              <p className="px-4 py-3 text-xs leading-6 text-ink/90">{data.summary}</p>
            ) : (
              <p className="px-4 py-3 text-xs text-muted">No summary was provided by the source.</p>
            )}
            <div className="flex flex-wrap gap-1.5 border-t border-line/60 px-4 py-2.5 text-[10px] text-muted">
              <Badge variant={data.verification_status === "verified" ? "bull" : data.verification_status === "demo" ? "demo" : "warn"}>{data.verification_status}</Badge>
              <span>Direction: <span className="text-ink">{data.sentiment}</span> (event sentiment label)</span>
              <span>· Evidence: <span className="text-ink">{formatPercent(data.evidence_quality, 0)}</span></span>
              <span>· Novelty: <span className="text-ink">{formatPercent(data.novelty_score, 0)}</span></span>
              {Array.isArray(data.meta?.matched_keywords) && (data.meta.matched_keywords as string[]).length > 0 ? (
                <span title="Deterministic keyword cues behind the category label">
                  · category cues: <span className="text-ink">{(data.meta.matched_keywords as string[]).join(", ")}</span>
                </span>
              ) : null}
              {data.cluster_relation ? (
                <Badge variant={clusterVariant(data.cluster_relation)}>
                  {CLUSTER_RELATION_LABELS[data.cluster_relation] ?? data.cluster_relation}
                </Badge>
              ) : null}
              {data.industries.map((industry) => <Badge key={industry} variant="outline">{industry}</Badge>)}
            </div>
          </Section>

          <Section title="Affected companies" description="Mentions carry role and relevance. A mention is not proof of material impact.">
            {data.entities.length === 0 ? (
              <EmptyState title="No companies mapped" description="Add instruments or aliases to improve entity matching." />
            ) : (
              <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Company</TableHead>
                    <TableHead>Ticker</TableHead>
                    <TableHead>Role</TableHead>
                    <TableHead className="text-right">Relevance</TableHead>
                    <TableHead className="text-right">Mapping confidence</TableHead>
                    <TableHead>Verification / evidence</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.entities.map((entity) => {
                    const ev = entity.evidence ?? {};
                    return (
                    <TableRow key={entity.id}>
                      <TableCell>
                        <Link to={`/stocks/${entity.instrument_id}`} className="text-xs hover:text-accent">
                          {entity.company_name ?? entity.instrument_id.slice(0, 8)}
                        </Link>
                      </TableCell>
                      <TableCell className="mono text-xs">{entity.ticker} <span className="text-muted">{entity.exchange}</span></TableCell>
                      <TableCell><Badge variant={entity.role === "subject" ? "bull" : "outline"}>{entity.role}</Badge></TableCell>
                      <TableCell className="mono text-right text-xs">{formatPercent(entity.relevance, 0)}</TableCell>
                      <TableCell className="mono text-right text-xs">{formatPercent(entity.confidence, 0)}</TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          <Badge variant={entity.review_status === "CONFIRMED" || entity.review_status === "CORRECTED" ? "bull" : "warn"}>{entity.review_status}</Badge>
                          <Badge variant="outline">{entity.mapping_class}</Badge>
                          {ev.resolution_state === "ambiguous" ? <Badge variant="critical">ambiguous</Badge> : null}
                        </div>
                        <div className="mt-1 max-w-[280px] space-y-0.5 text-[10px] leading-4 text-muted">
                          <p>
                            <span className="text-ink/80">{String(ev.matched_alias ?? "—")}</span>
                            {" via "}
                            {titleCase(String(ev.match_type ?? "—"))}
                            {ev.headline_match ? " · in headline" : ""}
                            {typeof ev.mentions === "number" ? ` · ${ev.mentions} mention(s)` : ""}
                          </p>
                          {typeof ev.rationale === "string" ? <p>{ev.rationale}</p> : null}
                          {typeof ev.excerpt === "string" && ev.excerpt ? (
                            <p className="italic">“{ev.excerpt}”</p>
                          ) : null}
                          {Array.isArray(ev.ambiguous_candidates) && ev.ambiguous_candidates.length > 0 ? (
                            <p className="text-warn">
                              Ambiguous surface form - also matches:{" "}
                              {(ev.ambiguous_candidates as Array<Record<string, unknown>>)
                                .map((c) => `${String(c.ticker ?? "?")} (${String(c.exchange ?? "?")})`)
                                .join(", ")}
                              . Held UNVERIFIED for review instead of guessing.
                            </p>
                          ) : null}
                        </div>
                        <details className="mt-1 text-[10px] text-muted">
                          <summary className="cursor-pointer">Raw evidence JSON</summary>
                          <pre className="max-w-[240px] overflow-x-auto whitespace-pre-wrap break-words">{JSON.stringify(entity.evidence, null, 2)}</pre>
                        </details>
                      </TableCell>
                    </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
              </div>
            )}
          </Section>

          <Section
            title="Story timeline"
            description="Every clustered report for this story, in publication order. Duplicate coverage, updates, corrections and conflicting reports keep their own source and timestamps - clustering is by text similarity, never a merge."
          >
            {!clusterDetail ? (
              <p className="px-4 py-3 text-xs text-muted">Loading cluster timeline…</p>
            ) : !clusterDetail.cluster ? (
              <EmptyState
                title="Not clustered (legacy record)"
                description="This event predates story clustering. It is shown as a single-report timeline and was not backfilled."
              />
            ) : (
              <>
                <p className="border-b border-line/60 px-4 py-2 text-[10px] text-muted">
                  {clusterDetail.cluster.member_count} report(s) · {clusterDetail.cluster.source_count} source(s) ·{" "}
                  {formatDateTime(clusterDetail.cluster.first_published_at)} → {formatDateTime(clusterDetail.cluster.last_published_at)}
                </p>
                <ol className="relative space-y-0 px-4 py-3">
                  {clusterDetail.members.map((member) => {
                    const similarity = member.meta?.cluster_similarity;
                    const isCurrent = member.id === data.id;
                    return (
                      <li key={member.id} className="relative border-l border-line pb-4 pl-4 last:pb-1">
                        <span
                          className={`absolute -left-[5px] top-1 h-2.5 w-2.5 rounded-full border ${
                            isCurrent ? "border-accent bg-accent" : "border-line bg-panel2"
                          }`}
                        />
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
                          <span className="mono">{formatDateTime(member.published_at)}</span>
                          <span>· {member.source_name ?? "unknown source"}</span>
                          <Badge variant={clusterVariant(member.cluster_relation)}>
                            {CLUSTER_RELATION_LABELS[member.cluster_relation ?? ""] ?? member.cluster_relation ?? "report"}
                          </Badge>
                          {typeof similarity === "number" ? (
                            <span>{Math.round(similarity * 100)}% similar to lead</span>
                          ) : null}
                          {isCurrent ? <Badge variant="info">this report</Badge> : null}
                          {member.cluster_relation === "conflicting" ? (
                            <span className="text-warn">
                              labels differ: {titleCase(member.event_category)} · {member.sentiment}
                            </span>
                          ) : null}
                        </div>
                        <Link to={`/events/${member.id}`} className="mt-0.5 block text-xs font-medium text-ink hover:text-accent">
                          {member.headline}
                        </Link>
                        {member.summary ? (
                          <p className="mt-0.5 line-clamp-2 text-[11px] leading-4 text-muted">{member.summary}</p>
                        ) : null}
                      </li>
                    );
                  })}
                </ol>
              </>
            )}
          </Section>

          <Section
            title="Other entity mentions"
            description="Executives, regulators, government bodies, sectors and countries named in the text. These are unresolved mentions - evidence that something was named, never a confirmed relationship or impact."
          >
            {data.entity_mentions?.length ? (
              <ul className="divide-y divide-line/50">
                {data.entity_mentions.map((mention) => {
                  const excerpt = typeof mention.evidence?.excerpt === "string" ? mention.evidence.excerpt : null;
                  return (
                    <li key={mention.id} className="space-y-0.5 px-4 py-2.5">
                      <div className="flex flex-wrap items-center gap-1.5 text-xs">
                        <span className="font-medium">{mention.mention_text}</span>
                        <Badge variant="outline">{mention.mention_type}</Badge>
                        <Badge
                          variant={
                            mention.resolution_state === "resolved"
                              ? "bull"
                              : mention.resolution_state === "ambiguous"
                                ? "critical"
                                : "warn"
                          }
                        >
                          {mention.resolution_state}
                        </Badge>
                        <span className="mono text-[10px] text-muted">{formatPercent(mention.confidence, 0)} lexical</span>
                        <Badge variant="outline">{mention.review_status}</Badge>
                      </div>
                      {excerpt ? <p className="text-[10px] italic leading-4 text-muted">“{excerpt}”</p> : null}
                      {mention.resolved_instrument_id ? (
                        <Link to={`/stocks/${mention.resolved_instrument_id}`} className="text-[10px] text-accent hover:underline">
                          linked instrument
                        </Link>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <EmptyState title="No other mentions detected" description="No executive, regulator, government body, sector or country mentions were extracted from this text." />
            )}
          </Section>

          <Section
            title="AI predictions"
            description={`${data.predictions.length} immutable snapshot(s). Probabilities are uncalibrated unless marked.`}
          >
            {data.predictions.length === 0 ? (
              <EmptyState
                title="No predictions yet"
                description="Run a prediction with an available model. Unavailable models are reported, never faked."
                action={<Button size="sm" onClick={runPrediction} disabled={predicting}><Sparkles className="h-3.5 w-3.5" /> Run baseline</Button>}
              />
            ) : (
              <div className="space-y-2 p-3">
                {data.predictions.map((prediction) => (
                  <PredictionCard key={prediction.id} prediction={prediction} showIdentity={false} />
                ))}
              </div>
            )}
          </Section>

          <Section title="Related events" description="Events linked through the same stored instrument mappings; this is association, not proof of causation.">
            {data.related_events.length === 0 ? (
              <EmptyState title="No linked events" description="No other stored event shares these mapped instruments." />
            ) : (
              <div className="divide-y divide-line/50">
                {data.related_events.map((related) => <EventCard key={related.id} event={related} dense />)}
              </div>
            )}
          </Section>

          {relationships && relationships.length > 0 ? (
            <Section title="Event relationship graph" description="Co-mentions and role-based relationships extracted from this event.">
              <ul className="divide-y divide-line/50">
                {relationships.map((relationship) => (
                  <li key={relationship.id} className="flex items-center justify-between gap-2 px-4 py-2 text-xs">
                    <span className="font-mono text-[10px] text-muted">
                      {relationship.from_instrument_id.slice(0, 8)} → {relationship.to_entity_id.slice(0, 8)}
                    </span>
                    <Badge variant="outline">{relationship.relationship_type}</Badge>
                    <span className="mono text-[10px] text-muted">{formatPercent(relationship.confidence, 0)}</span>
                  </li>
                ))}
              </ul>
            </Section>
          ) : null}
        </div>

        <div className="space-y-4">
          <Section title="Timeline & provenance" description="Original timestamps preserved; everything normalized to UTC for processing.">
            <dl className="divide-y divide-line/50 text-xs">
              {[
                ["Published (UTC)", formatDateTime(data.published_at)],
                ["Published (original)", data.published_at_original ?? "not provided"],
                ["Original timezone", data.original_timezone ?? "unknown"],
                ["First seen", formatDateTime(data.first_seen_at)],
                ["Status", data.status],
                ["Evaluation", data.evaluation_status ?? "none"],
                ["Mapping verification", data.verification_status],
                ["Dedup group", data.dedup_group.slice(0, 16)],
                ["Cluster relation", data.cluster_relation ? (CLUSTER_RELATION_LABELS[data.cluster_relation] ?? data.cluster_relation) : "unclustered (legacy)"],
                ["Cluster size", data.cluster ? `${data.cluster.member_count} report(s) · ${data.cluster.source_count} source(s)` : "—"],
                ["Raw document", data.raw_document_status ?? "unknown"],
              ].map(([label, value]) => (
                <div key={label} className="flex justify-between gap-3 px-4 py-2">
                  <dt className="shrink-0 text-muted">{label}</dt>
                  <dd className="max-w-[60%] truncate text-right">{value}</dd>
                </div>
              ))}
            </dl>
          </Section>

          <Section title="Data provenance" description="Provider and normalized-record traceability. The raw provider payload is intentionally not exposed.">
            <dl className="divide-y divide-line/50 text-xs">
              {[
                ["Source key", String(data.provenance.source_key ?? "unknown")],
                ["Source record", String(data.provenance.raw_document_id ?? "unavailable")],
                ["Raw document status", data.raw_document_status ?? "unknown"],
                ["Event hash", String(data.provenance.event_content_hash ?? "unavailable")],
                ["Raw document hash", String(data.provenance.raw_document_content_hash ?? "unavailable")],
                ["Record class", data.is_synthetic ? "synthetic demo" : "stored provider record"],
              ].map(([label, value]) => <div key={label} className="flex justify-between gap-3 px-4 py-2"><dt className="shrink-0 text-muted">{label}</dt><dd className="max-w-[65%] break-all text-right text-[10px]">{value}</dd></div>)}
            </dl>
          </Section>

          <Section title="Alerting context" description="How this event could become a notification.">
            <ul className="space-y-2 px-4 py-3 text-[11px] leading-5 text-muted">
              <li>· Priority is derived from impact, evidence quality, source reliability and model disagreement.</li>
              <li>· Low-evidence or rumour-grade sources are capped regardless of headline drama.</li>
              <li>· Quiet hours suppress non-critical push but never delete history.</li>
              <li>· One notification per event (deduplicated).</li>
            </ul>
          </Section>

          <Section title="Compact view" description="Same record as it appears in the feed.">
            <EventCard event={data} dense />
          </Section>
        </div>
      </div>
    </div>
  );
}
