import { Radio, RefreshCw, Zap } from "lucide-react";
import { useEffect, useState } from "react";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { StatCard } from "@/components/common/stat-card";
import { EventCard } from "@/components/events/event-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { SegmentedTabs } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi, usePolling } from "@/hooks/useApi";
import { api, buildQuery } from "@/lib/api";
import type { EventList } from "@/lib/types";

export default function BreakingNewsPage() {
  const [range, setRange] = useState("6");
  const [autoRefresh, setAutoRefresh] = useState(true);

  const { data, loading, error, refetch } = useApi(
    () =>
      api.get<EventList>(
        `/events${buildQuery({ since_hours: Number(range), limit: 40, order: "published_desc" })}`,
      ),
    [range],
  );
  usePolling(refetch, 60_000, autoRefresh);
  useEffect(() => {
    document.title = "Breaking News · MarketPulse AI";
  }, []);

  const items = data?.items ?? [];
  const predicted = items.filter((event) => event.prediction_count > 0).length;
  const highEvidence = items.filter((event) => event.evidence_quality >= 0.7).length;

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Rapid response"
        title="Breaking News"
        description="The freshest events, newest first. Push alerts are deliberately prioritised server-side - not every headline becomes a notification."
        actions={
          <>
            <SegmentedTabs
              options={[
                { value: "6", label: "6h" },
                { value: "24", label: "24h" },
                { value: "48", label: "48h" },
              ]}
              value={range}
              onChange={setRange}
            />
            <Button variant="secondary" size="sm" onClick={refetch}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
          </>
        }
      />

      <DataModeBanner mode={data?.data_mode} />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatCard label="Events in window" value={items.length} icon={<Zap className="h-4 w-4" />} />
        <StatCard label="With predictions" value={predicted} icon={<Radio className="h-4 w-4" />} tone="info" />
        <StatCard label="High evidence" value={highEvidence} hint="evidence ≥ 70%" tone="bull" />
        <StatCard
          label="Auto-refresh"
          value={autoRefresh ? "60s" : "off"}
          hint="toggle to pause"
          tone={autoRefresh ? "bull" : "default"}
        />
      </div>

      <div className="flex items-center justify-between">
        <Badge variant={autoRefresh ? "live" : "outline"}>
          <span className={`h-1.5 w-1.5 rounded-full ${autoRefresh ? "animate-pulse bg-bull" : "bg-muted"}`} />
          {autoRefresh ? "polling every 60s" : "polling paused"}
        </Badge>
        <Button variant="ghost" size="sm" onClick={() => setAutoRefresh((value) => !value)}>
          {autoRefresh ? "Pause" : "Resume"} auto-refresh
        </Button>
      </div>

      {error ? (
        <ErrorState message={error} onRetry={refetch} />
      ) : loading && !data ? (
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <Card>
          <EmptyState
            title="No breaking events in this window"
            description="Collect fresh data from the Sources page, or widen the time window."
          />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          {items.map((event) => (
            <EventCard key={event.id} event={event} />
          ))}
        </Card>
      )}
    </div>
  );
}
