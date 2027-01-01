import { useCallback, useEffect, useState } from "react";
import { Database, Download, Upload } from "lucide-react";
import { Modal } from "@/components/feedback/modal";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/feedback/toast";
import { describeError } from "@/lib/errors";
import { signalsApi } from "@/lib/market-tools";

interface ConstituentStatusRow {
  index_code: string;
  exchange: string;
  count: number;
  dataset_date: string | null;
  dataset_source: string | null;
  imported_at: string | null;
}

const TEMPLATE = `index_code,exchange,symbol,company_name
NIFTY50,NSE,RELIANCE,Reliance Industries Ltd
NIFTY50,NSE,TCS,Tata Consultancy Services Ltd
SENSEX,BSE,500325,RELIANCE INDUSTRIES LTD`;

export function ConstituentsModal({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported?: () => void;
}) {
  const toast = useToast();
  const [rows, setRows] = useState<ConstituentStatusRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [csv, setCsv] = useState("");
  const [source, setSource] = useState("");
  const [datasetDate, setDatasetDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [sourceUrl, setSourceUrl] = useState("");
  const [replaceIndex, setReplaceIndex] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows((await signalsApi.constituentStatus()) as unknown as ConstituentStatusRow[]);
    } catch (err) {
      const d = describeError(err, { area: "settings" });
      toast.error(d.title, d.message);
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const downloadTemplate = () => {
    const blob = new Blob([TEMPLATE], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "index-constituents-template.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const submit = async () => {
    if (!csv.trim() || !source.trim() || !datasetDate) {
      toast.warning("Missing details", "Provide the CSV, dataset source and dataset date.");
      return;
    }
    setSubmitting(true);
    try {
      const result = await signalsApi.importConstituents({
        csv,
        dataset_source: source.trim(),
        dataset_date: new Date(`${datasetDate}T00:00:00Z`).toISOString(),
        dataset_url: sourceUrl.trim() || null,
        replace_index: replaceIndex,
      });
      toast.success(
        "Constituent dataset imported",
        `Inserted ${result.inserted ?? 0}, updated ${result.updated ?? 0}, created ${result.instruments_created ?? 0} instruments.`,
      );
      setCsv("");
      await load();
      onImported?.();
    } catch (err) {
      const d = describeError(err, { area: "settings", action: "import constituents" });
      toast.error(d.title, d.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title="Index constituent datasets"
      description="Angel One does not supply index lists. Import a dated, attributed constituent CSV from a reliable dataset. Nothing is fabricated."
      icon={<Database className="h-5 w-5 text-accent" />}
      busy={submitting}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={submitting}>Close</Button>
          <Button onClick={submit} disabled={submitting || !csv.trim()}>
            <Upload className="h-4 w-4" /> {submitting ? "Importing…" : "Import dataset"}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <section>
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-muted">Loaded datasets</h3>
            <Button variant="ghost" size="sm" onClick={downloadTemplate}>
              <Download className="h-3.5 w-3.5" /> CSV template
            </Button>
          </div>
          {loading ? (
            <div className="space-y-2">
              {[0, 1].map((i) => <Skeleton key={i} className="h-10 w-full" />)}
            </div>
          ) : rows.length === 0 ? (
            <p className="rounded-lg border border-dashed border-line px-4 py-5 text-center text-xs text-muted">
              No constituent dataset loaded. Index universes (NIFTY 50, SENSEX, …) stay unavailable until one is imported.
            </p>
          ) : (
            <div className="overflow-hidden rounded-lg border border-line">
              <table className="w-full text-left text-xs">
                <thead className="bg-panel2 text-[10px] uppercase tracking-wider text-muted">
                  <tr>
                    <th className="px-3 py-2">Index</th>
                    <th className="px-3 py-2">Exchange</th>
                    <th className="px-3 py-2 text-right">Symbols</th>
                    <th className="px-3 py-2">Dataset date</th>
                    <th className="px-3 py-2">Source</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={`${r.index_code}-${r.exchange}`} className="border-t border-line/50">
                      <td className="px-3 py-2 font-bold text-ink">{r.index_code}</td>
                      <td className="px-3 py-2 text-muted">{r.exchange}</td>
                      <td className="mono px-3 py-2 text-right text-ink">{r.count}</td>
                      <td className="px-3 py-2 text-muted">{r.dataset_date ?? "—"}</td>
                      <td className="max-w-[160px] truncate px-3 py-2 text-muted" title={r.dataset_source ?? ""}>{r.dataset_source ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="space-y-3 rounded-xl border border-line/70 bg-bg/30 p-4">
          <h3 className="text-xs font-bold uppercase tracking-wider text-muted">Import new CSV</h3>
          <div className="grid gap-2 sm:grid-cols-3">
            <label className="block">
              <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Source name *</span>
              <Input value={source} onChange={(e) => setSource(e.target.value)} placeholder="e.g. NSE official list" />
            </label>
            <label className="block">
              <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Dataset date *</span>
              <Input type="date" value={datasetDate} onChange={(e) => setDatasetDate(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">Source URL</span>
              <Input value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} placeholder="https://…" />
            </label>
          </div>
          <label className="block">
            <span className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-muted">
              CSV content * (columns: index_code, exchange, symbol, company_name)
            </span>
            <textarea
              value={csv}
              onChange={(e) => setCsv(e.target.value)}
              rows={6}
              spellCheck={false}
              placeholder={"index_code,exchange,symbol,company_name\nNIFTY50,NSE,RELIANCE,Reliance Industries Ltd"}
              className="w-full rounded-lg border border-line bg-panel2 px-3 py-2 font-mono text-[11px] leading-5 text-ink placeholder:text-muted/60 focus-ring"
            />
          </label>
          <label className="flex items-center gap-2 text-[11px] text-muted">
            <input
              type="checkbox"
              checked={replaceIndex}
              onChange={(e) => setReplaceIndex(e.target.checked)}
              className="h-3.5 w-3.5 accent-[#4f8cff]"
            />
            Replace existing rows for every index_code present in this file
          </label>
        </section>
      </div>
    </Modal>
  );
}
