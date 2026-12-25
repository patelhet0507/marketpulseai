import { KeyRound, RefreshCw, Save, ShieldCheck, Trash2 } from "lucide-react";
import { SecurityPanel } from "@/components/auth/security-panel";
import { useState } from "react";
import { Link } from "react-router-dom";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { API_BASE_URL, ApiError, api, getStoredApiKey, setStoredApiKey } from "@/lib/api";
import type { AuditLog, Page, Setting } from "@/lib/types";
import { formatDateTime, titleCase } from "@/lib/utils";

interface PublicSettings {
  app_name: string;
  environment: string;
  demo_mode: boolean;
  auth_required: boolean;
  push_server_enabled: boolean;
  providers: Record<string, boolean>;
  rate_limit_per_minute: number;
}

const EDITABLE_SETTINGS = new Set(["ui", "research"]);

export default function SettingsPage() {
  const [apiKey, setApiKey] = useState(getStoredApiKey());
  const [keyMessage, setKeyMessage] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: publicSettings, loading: publicLoading, error: publicError, refetch: refetchPublic } = useApi(
    () => api.get<PublicSettings>("/settings/public"),
    [],
  );
  const { data: settings, refetch: refetchSettings } = useApi(() => api.get<Setting[]>("/settings"), []);
  const { data: audit, refetch: refetchAudit } = useApi(
    () => api.get<Page<AuditLog>>("/audit?limit=15"),
    [],
  );

  const saveKey = () => {
    setStoredApiKey(apiKey.trim());
    setKeyMessage(apiKey.trim() ? "API key stored locally in this browser." : "API key cleared.");
    refetchPublic();
  };

  const saveSetting = async (key: string) => {
    setActionError(null);
    try {
      const parsed = JSON.parse(draft) as Record<string, unknown>;
      await api.put(`/settings/${key}`, { value: parsed });
      setEditing(null);
      refetchSettings();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : err instanceof SyntaxError ? "Invalid JSON" : String(err));
    }
  };

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Configuration"
        title="Settings"
        description="Local API credentials, server feature flags, configurable preferences and the audit trail. Secrets never leave the server."
        actions={
          <Button variant="secondary" size="sm" onClick={() => { refetchPublic(); refetchSettings(); refetchAudit(); }}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        }
      />

      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><KeyRound className="h-4 w-4 text-accent" /> API access</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div>
              <Label htmlFor="api-key">Application API key</Label>
              <div className="mt-1 flex gap-2">
                <Input
                  id="api-key"
                  type="password"
                  autoComplete="off"
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                  placeholder="Paste the API_KEY configured on the backend"
                />
                <Button onClick={saveKey}><Save className="h-3.5 w-3.5" /> Save</Button>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label="Clear API key"
                  onClick={() => { setApiKey(""); setStoredApiKey(""); setKeyMessage("API key cleared."); }}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
              <p className="mt-1.5 text-[10px] leading-4 text-muted">
                Legacy single-user key stored in this browser's localStorage and sent only as the{" "}
                <span className="mono">X-API-Key</span> header. User accounts use HttpOnly cookies and in-memory
                short-lived access tokens instead; manage personal keys in Account &amp; security above.
                Experiment/Colab tokens are different and must never be entered here.
              </p>
              {keyMessage ? <p className="mt-1 text-[10px] text-bull">{keyMessage}</p> : null}
            </div>
            <div className="rounded-lg border border-line bg-panel2 px-3 py-2 text-[10px] leading-4 text-muted">
              <p>API base URL: <span className="mono text-ink">{API_BASE_URL}</span></p>
              <p className="mt-1">Set <span className="mono">VITE_API_BASE_URL</span> at build time to point at your FastAPI backend.</p>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-bull" /> Runtime configuration</CardTitle>
          </CardHeader>
          <CardContent>
            {publicLoading ? (
              <Skeleton className="h-32" />
            ) : publicError ? (
              <ErrorState message={publicError} onRetry={refetchPublic} />
            ) : !publicSettings ? (
              <EmptyState title="No public settings" />
            ) : (
              <div className="space-y-2 text-xs">
                {[
                  ["Application", publicSettings.app_name],
                  ["Environment", publicSettings.environment],
                  ["API key required", publicSettings.auth_required ? "yes" : "no (development)"],
                  ["Demo mode", publicSettings.demo_mode ? "enabled" : "disabled"],
                  ["Push server (FCM)", publicSettings.push_server_enabled ? "enabled" : "disabled"],
                  ["Rate limit", `${publicSettings.rate_limit_per_minute} req/min`],
                ].map(([label, value]) => (
                  <div key={label} className="flex items-center justify-between border-b border-line/40 pb-1.5">
                    <span className="text-muted">{label}</span>
                    <span>{value}</span>
                  </div>
                ))}
                <div className="flex flex-wrap gap-1 pt-1">
                  {Object.entries(publicSettings.providers).map(([key, enabled]) => (
                    <Badge key={key} variant={enabled ? "bull" : "outline"}>{key.replace(/_/g, " ")} {enabled ? "on" : "off"}</Badge>
                  ))}
                </div>
                <p className="pt-1 text-[10px] text-muted">
                  Notification preferences and watchlists have dedicated pages:{" "}
                  <Link to="/notifications" className="text-accent hover:underline">Notifications</Link> ·{" "}
                  <Link to="/watchlists" className="text-accent hover:underline">Watchlists</Link>
                </p>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <SecurityPanel />

      <Section title="Stored preferences" description="Server-side settings. Only non-sensitive keys are editable here.">
        {!settings || settings.length === 0 ? (
          <EmptyState title="No stored settings" />
        ) : (
          <ul className="divide-y divide-line/50">
            {settings.map((setting) => (
              <li key={setting.key} className="px-4 py-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="mono text-xs font-medium">{setting.key}</span>
                    {EDITABLE_SETTINGS.has(setting.key) ? <Badge variant="outline">editable</Badge> : <Badge variant="default">managed elsewhere</Badge>}
                  </div>
                  {EDITABLE_SETTINGS.has(setting.key) ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setEditing(editing === setting.key ? null : setting.key);
                        setDraft(JSON.stringify(setting.value, null, 2));
                      }}
                    >
                      {editing === setting.key ? "Cancel" : "Edit"}
                    </Button>
                  ) : null}
                </div>
                {editing === setting.key ? (
                  <div className="mt-2 space-y-2">
                    <textarea
                      aria-label={`JSON value for setting ${setting.key}`}
                      value={draft}
                      onChange={(event) => setDraft(event.target.value)}
                      rows={6}
                      className="focus-ring w-full rounded-lg border border-line bg-panel2 p-2 font-mono text-[11px] text-ink"
                    />
                    <Button size="sm" onClick={() => saveSetting(setting.key)}>Save JSON</Button>
                  </div>
                ) : (
                  <pre className="mt-1 max-h-32 overflow-auto rounded-md bg-bg/60 p-2 font-mono text-[10px] leading-4 text-muted">
                    {JSON.stringify(setting.value, null, 2)}
                  </pre>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Audit trail" description="Write actions recorded server-side with actor and request origin.">
        {!audit || audit.items.length === 0 ? (
          <EmptyState title="No audit entries yet" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>Actor</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Entity</TableHead>
                <TableHead>Detail</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {audit.items.map((entry) => (
                <TableRow key={entry.id}>
                  <TableCell className="whitespace-nowrap text-[10px] text-muted">{formatDateTime(entry.created_at)}</TableCell>
                  <TableCell className="text-xs">{entry.actor}</TableCell>
                  <TableCell className="mono text-[11px]">{entry.action}</TableCell>
                  <TableCell className="text-[10px] text-muted">{entry.entity_type ?? "—"} {entry.entity_id ? `· ${entry.entity_id.slice(0, 8)}` : ""}</TableCell>
                  <TableCell className="max-w-[320px] truncate text-[10px] text-muted" title={JSON.stringify(entry.detail)}>
                    {JSON.stringify(entry.detail)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <div className="rounded-lg border border-line bg-panel2 px-4 py-3 text-[11px] leading-5 text-muted">
        <p className="font-medium text-ink">Research-only scope</p>
        MarketPulse AI never places orders or connects to a brokerage account. Predictions are research outputs, not
        investment advice. {titleCase("all external content is treated as untrusted data")}.
      </div>
    </div>
  );
}
