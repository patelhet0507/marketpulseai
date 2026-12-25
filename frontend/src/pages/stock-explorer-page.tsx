import { ChevronLeft, ChevronRight, FileUp, Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { PageHeader } from "@/components/common/page-header";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api, buildQuery } from "@/lib/api";
import type { Exchange, ImportReport, Instrument } from "@/lib/types";

const LIMIT = 40;

export default function StockExplorerPage() {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [exchange, setExchange] = useState("");
  const [sector, setSector] = useState("");
  const [assetType, setAssetType] = useState("");
  const [offset, setOffset] = useState(0);
  const [importExchange, setImportExchange] = useState("NSE");
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importReport, setImportReport] = useState<ImportReport | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  const { data: exchanges } = useApi(() => api.get<Exchange[]>("/exchanges"), []);
  const { data, loading, error, refetch } = useApi(
    () =>
      api.get<Instrument[]>(
        `/instruments${buildQuery({
          q: query || undefined,
          exchange: exchange || undefined,
          sector: sector || undefined,
          asset_type: assetType || undefined,
          limit: LIMIT,
          offset,
        })}`,
      ),
    [query, exchange, sector, assetType, offset],
  );

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setOffset(0);
    setQuery(q);
  };

  const runImport = async (preview: boolean) => {
    if (!importFile) return;
    setImporting(true);
    setImportError(null);
    setImportReport(null);
    try {
      const csv = await importFile.text();
      const path = preview ? "/instruments/import/preview" : "/instruments/import";
      const report = await api.post<ImportReport>(path, {
        csv,
        exchange_code: importExchange || undefined,
      });
      setImportReport(report);
      if (!preview) refetch();
    } catch (err) {
      setImportError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Company lookup"
        title="Stock Explorer"
        description="Search the instrument universe by ticker, name, exchange or sector. Every company links to its intelligence page."
      />

      <Card className="space-y-2 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-wider text-muted">Import instruments CSV</span>
          <Select value={importExchange} onChange={(e) => setImportExchange(e.target.value)} className="h-8 w-auto text-xs" aria-label="Default exchange for import">
            <option value="">Exchange from CSV</option>
            {(exchanges ?? []).map((item) => (
              <option key={item.id} value={item.code}>{item.code}</option>
            ))}
          </Select>
          <input
            type="file"
            accept=".csv,text/csv"
            onChange={(event) => setImportFile(event.target.files?.[0] ?? null)}
            className="text-[10px] text-muted file:mr-2 file:rounded-md file:border file:border-line file:bg-panel2 file:px-2 file:py-1 file:text-[10px] file:text-ink"
            aria-label="Instruments CSV file"
          />
          <Button size="sm" variant="secondary" disabled={!importFile || importing} onClick={() => runImport(true)}>
            Preview
          </Button>
          <Button size="sm" variant="secondary" disabled={!importFile || importing} onClick={() => runImport(false)}>
            <FileUp className="h-3.5 w-3.5" /> {importing ? "Working…" : "Import"}
          </Button>
          <span className="text-[10px] text-muted">
            Columns: ticker,name,exchange,isin,sector,industry,country,currency,aliases,provider_symbols,listings,asset_type,status
          </span>
        </div>
        {importError ? <p className="text-[10px] text-bear">{importError}</p> : null}
        {importReport ? (
          <div className="rounded-md border border-line bg-panel2 px-2.5 py-2 text-[10px] text-muted">
            <span className="text-bull">
              {importReport.preview ? "Preview — nothing imported" : `${importReport.imported} imported`}
            </span>{" "}
            · {importReport.updated} updated ·{" "}
            {importReport.skipped} skipped · {importReport.conflicts} conflicts · {importReport.rows} rows
            {Object.keys(importReport.by_asset_type ?? {}).length > 0 ? (
              <span> · {Object.entries(importReport.by_asset_type).map(([k, v]) => `${k}:${v}`).join(", ")}</span>
            ) : null}
            {importReport.errors.slice(0, 3).map((rowError) => <p key={rowError} className="text-bear/80">{rowError}</p>)}
            {importReport.warnings.slice(0, 3).map((warning) => <p key={warning} className="text-warn/80">{warning}</p>)}
          </div>
        ) : null}
      </Card>

      <Card className="p-3">
        <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <Input
              aria-label="Search instruments by ticker or company name"
              value={q}
              onChange={(event) => setQ(event.target.value)}
              placeholder="e.g. RELIANCE, Apple, NVDA"
              className="pl-8"
            />
          </div>
          <Select value={exchange} aria-label="Filter instruments by exchange" onChange={(e) => { setExchange(e.target.value); setOffset(0); }} className="w-auto">
            <option value="">All exchanges</option>
            {(exchanges ?? []).map((item) => (
              <option key={item.id} value={item.code}>{item.code}</option>
            ))}
          </Select>
          <Input
            aria-label="Filter instruments by sector"
            value={sector}
            onChange={(event) => { setSector(event.target.value); setOffset(0); }}
            placeholder="Sector"
            className="w-36"
          />
          <Select value={assetType} aria-label="Filter instruments by asset type" onChange={(e) => { setAssetType(e.target.value); setOffset(0); }} className="w-auto">
            <option value="">All asset types</option>
            {["equity", "index", "etf", "adr", "gdr", "bond", "fund", "commodity", "fx", "other"].map((type) => (
              <option key={type} value={type}>{type}</option>
            ))}
          </Select>
          <Button type="submit">Search</Button>
        </form>
      </Card>

      {error ? (
        <ErrorState message={error} onRetry={refetch} />
      ) : loading ? (
        <div className="space-y-2">
          {Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-10" />)}
        </div>
      ) : !data || data.length === 0 ? (
        <Card>
          <EmptyState title="No instruments found" description="Try a different query or import more instruments." />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Ticker</TableHead>
                <TableHead>Company</TableHead>
                <TableHead>Exchange</TableHead>
                <TableHead>Asset / Status</TableHead>
                <TableHead>Sector / Industry</TableHead>
                <TableHead>Country</TableHead>
                <TableHead>Aliases</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.map((instrument) => (
                <TableRow key={instrument.id}>
                  <TableCell>
                    <Link to={`/stocks/${instrument.id}`} className="mono text-xs font-medium text-accent hover:underline">
                      {instrument.ticker}
                    </Link>
                  </TableCell>
                  <TableCell className="max-w-[240px] truncate text-xs">{instrument.name}</TableCell>
                  <TableCell className="text-xs">{instrument.exchange_code ?? "—"}</TableCell>
                  <TableCell className="text-xs">
                    <span className="capitalize">{instrument.asset_type}</span>
                    <span className="ml-1 text-[10px] text-muted">{instrument.status}</span>
                  </TableCell>
                  <TableCell className="text-xs text-muted">
                    {instrument.sector ?? "—"}
                    {instrument.industry ? <span className="block text-[10px]">{instrument.industry}</span> : null}
                  </TableCell>
                  <TableCell className="text-xs">{instrument.country ?? "—"}</TableCell>
                  <TableCell className="max-w-[200px] truncate text-[10px] text-muted">
                    {(instrument.aliases ?? []).join(", ") || "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between border-t border-line/60 px-4 py-2.5 text-[10px] text-muted">
            <span>Showing {offset + 1}–{offset + data.length}</span>
            <div className="flex gap-1">
              <Button size="sm" variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - LIMIT))}>
                <ChevronLeft className="h-3.5 w-3.5" /> Prev
              </Button>
              <Button size="sm" variant="secondary" disabled={data.length < LIMIT} onClick={() => setOffset(offset + LIMIT)}>
                Next <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
}
