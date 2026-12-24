import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";
import { SentimentBadge, StatusBadge, SyntheticBadge } from "@/components/common/domain-badges";
import { Badge } from "@/components/ui/badge";
import type { EventItem } from "@/lib/types";
import { formatDateTime, relativeTime, titleCase, truncate } from "@/lib/utils";

const CLUSTER_RELATION_LABELS: Record<string, string> = {
  duplicate_coverage: "duplicate coverage",
  update: "story update",
  correction: "correction",
  conflicting: "conflicting report",
};

function clusterBadgeVariant(relation: string) {
  if (relation === "conflicting") return "critical" as const;
  if (relation === "correction") return "warn" as const;
  if (relation === "update") return "info" as const;
  return "outline" as const;
}

export function EventCard({ event, dense = false }: { event: EventItem; dense?: boolean }) {
  const mappingConfidence = Math.max(0, ...event.entities.map((entity) => entity.confidence));
  return (
    <article className="group border-b border-line/50 px-4 py-3.5 transition-colors last:border-0 hover:bg-white/[0.015]">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted">
            <span className="font-semibold uppercase tracking-wider text-accent/80">
              {titleCase(event.event_category)}
            </span>
            <span className="text-muted/40">·</span>
            <span className="truncate">{event.source_name ?? "Unknown source"}</span>
            <span className="text-muted/40">·</span>
            <span title={`Published ${formatDateTime(event.published_at)}`}>Published {relativeTime(event.published_at)}</span>
            <span title={`First seen ${formatDateTime(event.first_seen_at)}`}>· detected {relativeTime(event.first_seen_at)}</span>
            <Badge variant={event.verification_status === "verified" ? "bull" : event.verification_status === "demo" ? "demo" : "warn"}>{event.verification_status}</Badge>
            {event.cluster_id && event.cluster_relation && CLUSTER_RELATION_LABELS[event.cluster_relation] ? (
              <Badge
                variant={clusterBadgeVariant(event.cluster_relation)}
                title="This report is clustered with other reports about the same story - open it to compare sources on the timeline"
              >
                {CLUSTER_RELATION_LABELS[event.cluster_relation]}
              </Badge>
            ) : null}
            {event.is_synthetic ? <SyntheticBadge /> : null}
            {event.country ? <Badge variant="outline">{event.country}</Badge> : null}
          </div>

          <Link
            to={`/events/${event.id}`}
            className="focus-ring block rounded-sm text-sm font-medium leading-5 text-ink hover:text-accent"
          >
            {event.headline}
          </Link>

          {event.summary && !dense ? (
            <p className="line-clamp-2 text-xs leading-5 text-muted">{truncate(event.summary, 280)}</p>
          ) : null}

          <div className="flex flex-wrap items-center gap-1.5">
            {event.entities.slice(0, 5).map((entity) => (
              <Link
                key={entity.id}
                to={`/stocks/${entity.instrument_id}`}
                className="focus-ring rounded-md border border-line bg-panel2 px-1.5 py-0.5 text-[10px] text-ink/80 hover:border-accent/40 hover:text-accent"
                title={`${entity.company_name ?? ""} · role ${entity.role} · relevance ${(entity.relevance * 100).toFixed(0)}%`}
              >
                <span className="mono font-medium">{entity.ticker ?? "?"}</span>
                <span className="ml-1 text-muted">{entity.exchange ?? ""}</span>
              </Link>
            ))}
            {event.entities.length === 0 ? (
              <span className="text-[10px] text-muted/60">No mapped company</span>
            ) : null}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 sm:shrink-0 sm:flex-col sm:items-end sm:gap-1.5">
          <SentimentBadge sentiment={event.sentiment} />
          <span className="text-[10px] text-muted">
            {event.prediction_count} prediction{event.prediction_count === 1 ? "" : "s"}
          </span>
          {event.evaluation_status ? <StatusBadge status={event.evaluation_status} /> : null}
          <span className="text-[10px] text-muted/70">evidence {(event.evidence_quality * 100).toFixed(0)}%</span>
          <span className="text-[10px] text-muted/70">novelty {(event.novelty_score * 100).toFixed(0)}%</span>
          {mappingConfidence > 0 ? <span className="text-[10px] text-muted/70">mapping {(mappingConfidence * 100).toFixed(0)}%</span> : null}
          {event.url ? (
            <a
              href={event.url}
              target="_blank"
              rel="noreferrer noopener"
              className="inline-flex items-center gap-1 text-[10px] text-accent hover:underline"
            >
              source <ExternalLink className="h-2.5 w-2.5" />
            </a>
          ) : null}
        </div>
      </div>
    </article>
  );
}
