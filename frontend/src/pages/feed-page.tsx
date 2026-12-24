import { Filter, RefreshCw, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { DataModeBanner } from "@/components/common/data-mode-banner";
import { PageHeader } from "@/components/common/page-header";
import { EventCard } from "@/components/events/event-card";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { api, buildQuery } from "@/lib/api";
import type { EventList, Instrument, Source } from "@/lib/types";

interface CategoryOption {
  key: string;
  label: string;
}

const PAGE_SIZE = 25;

export default function FeedPage() {
  const location = useLocation();
  const [q, setQ] = useState(() => new URLSearchParams(location.search).get("q") ?? "");
  const [debouncedQ, setDebouncedQ] = useState(q);
  const [category, setCategory] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [sinceHours, setSinceHours] = useState("72");
  const [sentiment, setSentiment] = useState("");
  const [country, setCountry] = useState("");
  const [market, setMarket] = useState("");
  const [sector, setSector] = useState("");
  const [company, setCompany] = useState("");
  const [instrumentId, setInstrumentId] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    setQ(new URLSearchParams(location.search).get("q") ?? "");
  }, [location.search]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQ(q), 350);
    return () => window.clearTimeout(timer);
  }, [q]);

  useEffect(() => {
    setOffset(0);
  }, [debouncedQ, category, sourceId, sinceHours, sentiment, country, market, sector, company, instrumentId, verificationStatus, fromDate, toDate]);

  const { data, loading, error, refetch } = useApi(
    () =>
      api.get<EventList>(
        `/events${buildQuery({
          q: debouncedQ || undefined,
          category: category || undefined,
          source_id: sourceId || undefined,
          sentiment: sentiment || undefined,
          country: country || undefined,
          market: market || undefined,
          sector: sector || undefined,
          company: company || undefined,
          instrument_id: instrumentId || undefined,
          verification_status: verificationStatus || undefined,
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          since_hours: fromDate || toDate ? undefined : sinceHours || undefined,
          limit: PAGE_SIZE,
          offset,
        })}`,
      ),
    [debouncedQ, category, sourceId, sinceHours, sentiment, country, market, sector, company, instrumentId, verificationStatus, fromDate, toDate, offset],
  );
  const { data: sources } = useApi(() => api.get<Source[]>("/sources"), []);
  const { data: categories } = useApi(() => api.get<CategoryOption[]>("/events/categories"), []);
  const { data: filterOptions } = useApi(
    () => api.get<{ countries: string[]; sectors: string[]; exchanges: string[] }>("/instrument-filters"),
    [],
  );
  const { data: instruments } = useApi(
    () => api.get<Instrument[]>(`/instruments?limit=100${company ? `&q=${encodeURIComponent(company)}` : ""}`),
    [company],
  );

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Signal stream"
        title="Global Intelligence Feed"
        description="Normalized events with preserved timestamps, source attribution, company linkage and prediction status. Duplicates are collapsed before they reach this view."
        actions={
          <Button variant="secondary" size="sm" onClick={refetch}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        }
      />

      <DataModeBanner mode={data?.data_mode} />

      <Card className="grid grid-cols-1 gap-2 p-3 sm:grid-cols-2 xl:grid-cols-4">
        <Input value={q} onChange={(event) => setQ(event.target.value)} placeholder="Search headline" aria-label="Search event headlines" />
        <Select value={category} onChange={(event) => setCategory(event.target.value)} aria-label="Event category">
          <option value="">All categories</option>
          {(categories ?? []).map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
        </Select>
        <Select value={sentiment} onChange={(event) => setSentiment(event.target.value)} aria-label="Event sentiment">
          <option value="">All directions</option>
          {[["positive", "Positive"], ["negative", "Negative"], ["neutral", "Neutral"], ["mixed", "Mixed"]].map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
        <Select value={sourceId} onChange={(event) => setSourceId(event.target.value)} aria-label="Filter by source">
          <option value="">All sources</option>
          {(sources ?? []).map((source) => <option key={source.id} value={source.id}>{source.name}</option>)}
        </Select>
        <Select value={country} onChange={(event) => setCountry(event.target.value)} aria-label="Filter by source country">
          <option value="">All countries</option>
          {(filterOptions?.countries ?? []).map((value) => <option key={value} value={value}>{value}</option>)}
        </Select>
        <Select value={market} onChange={(event) => setMarket(event.target.value)} aria-label="Filter by market exchange">
          <option value="">All markets</option>
          {(filterOptions?.exchanges ?? []).map((value) => <option key={value} value={value}>{value}</option>)}
        </Select>
        <Select value={sector} onChange={(event) => setSector(event.target.value)} aria-label="Filter by sector">
          <option value="">All sectors</option>
          {(filterOptions?.sectors ?? []).map((value) => <option key={value} value={value}>{value}</option>)}
        </Select>
        <Input value={company} onChange={(event) => { setCompany(event.target.value); setInstrumentId(""); }} placeholder="Company or ticker" aria-label="Filter by company or ticker" />
        <Select value={instrumentId} onChange={(event) => setInstrumentId(event.target.value)} aria-label="Filter by instrument">
          <option value="">All instruments</option>
          {(instruments ?? []).map((instrument) => <option key={instrument.id} value={instrument.id}>{instrument.ticker} · {instrument.exchange_code ?? ""} · {instrument.name}</option>)}
        </Select>
        <Select value={verificationStatus} onChange={(event) => setVerificationStatus(event.target.value)} aria-label="Verification and data status">
          <option value="">All records</option>
          <option value="verified">Verified mappings</option>
          <option value="unverified">Unverified mappings</option>
          <option value="demo">Demo records</option>
        </Select>
        <Input type="date" value={fromDate} onChange={(event) => setFromDate(event.target.value)} aria-label="Published from date" />
        <Input type="date" value={toDate} onChange={(event) => setToDate(event.target.value)} aria-label="Published to date" />
        {!fromDate && !toDate ? (
          <Select value={sinceHours} onChange={(event) => setSinceHours(event.target.value)} aria-label="Recent time window">
            <option value="6">Last 6 hours</option><option value="24">Last 24 hours</option><option value="72">Last 3 days</option><option value="168">Last 7 days</option><option value="720">Last 30 days</option>
          </Select>
        ) : <p className="self-center text-xs text-muted">Date range is applied in UTC.</p>}
      </Card>

      {error ? (
        <ErrorState message={error} onRetry={refetch} />
      ) : loading ? (
        <div className="space-y-2">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      ) : !data || data.items.length === 0 ? (
        <Card>
          <EmptyState
            title="No events match these filters"
            description="Run ingestion from the Sources page, widen the time range, or clear the search filters."
            icon={<Filter className="h-5 w-5" />}
          />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          {data.items.map((event) => (
            <EventCard key={event.id} event={event} />
          ))}
          <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
        </Card>
      )}
    </div>
  );
}
