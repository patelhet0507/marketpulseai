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
import { Input, Label, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { API_BASE_URL, ApiError, api, getStoredApiKey, setStoredApiKey } from "@/lib/api";
import type { AuditLog, Page, PersonalApiKey, Setting } from "@/lib/types";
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

const PROVIDERS = [
  "alpha_vantage", "finnhub", "twelve_data", "polygon", "financial_modeling_prep",
  "fred", "newsapi", "openai", "anthropic", "gemini", "groq", "cohere", "generic",
] as const;

interface ProviderCredential {
  id: string;
  provider: string;
  label: string;
  masked_hint: string;
  status: string;
  last_validated_at?: string | null;
}

// Distinct key type labels for UI clarity
enum KeyType {
  LEGACY = "legacy",
  PROVIDER = "provider", 
  PERSONAL = "personal",
}

interface KeyTypeInfo {
  keyType: KeyType;
  label: string;
  description: string;
  placeholder: string;
  hint: string;
}

// The three distinct credential types, never to be confused:
// 1. Legacy single-user key (browser localStorage, X-API-Key header) - old auth mechanism
// 2. Provider API keys (server-encrypted, per-account) - external service keys (Gemini, Finnhub, etc.)
// 3. Personal API keys (JWT, generated server-side, scoped) - client authentication tokens
const KEY_TYPE_INFO: Record<KeyType, KeyTypeInfo> = {
  [KeyType.LEGACY]: {
    keyType: KeyType.LEGACY,
    label: "Legacy API Key",
    description: "Old single-user key stored in browser localStorage. Sent as X-API-Key header. " +
                 "User accounts use HttpOnly cookies / access tokens. " +
                 "Experiment/Colab tokens must never be entered here.",
    placeholder: "Paste legacy API key (optional)",
    hint: "This is a legacy key. For provider keys, use the section below.",
  },
  [KeyType.PROVIDER]: {
    keyType: KeyType.PROVIDER,
    label: "Provider API Key",
    description: "Encrypted per-account key for external services (Gemini, Finnhub, Alpha Vantage, etc.). " +
                 "Stored server-side, never exposed in responses. " +
                 "Each account has isolated credentials; other users cannot see or overwrite them.",
    placeholder: "Enter provider API key",
    hint: "Paste the key obtained from the provider's developer portal. "
          "Supported: finnhub, gemini, alpha_vantage, twelve_data, polygon, openai, anthropic, groq, cohere.",
  },
  [KeyType.PERSONAL]: {
    keyType: KeyType.PERSONAL,
    label: "Personal API Key",
    description: "Generated JWT token with scoped permissions. Used for client authentication. " +
                 "Managed in the Account & security section. " +
                 "Has scopes, expiry, and can be rotated or revoked.",
    placeholder: "N/A - generate or manage in security panel",
    hint: "Personal keys are managed separately. Use the Generate API key button below or manage in Account & security.",
  },
};

export default function SettingsPage() {
  const [apiKey, setApiKey] = useState(getStoredApiKey());
  const [keyMessage, setKeyMessage] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [keyType, setKeyType] = useState<KeyType>(KeyType.LEGACY);

  const { data: publicSettings, loading: publicLoading, error: publicError, refetch: refetchPublic } = useApi(
    () => api.get<PublicSettings>("/settings/public"),
    [],
  );
  const { data: settings, refetch: refetchSettings } = useApi(() => api.get<Setting[]>("/settings"), []);
  const { data: audit, refetch: refetchAudit } = useApi(
    () => api.get<Page<AuditLog>>("/audit?limit=15"),
    [],
  );
  const { data: credentials, refetch: refetchCredentials } = useApi(
    () => api.get<ProviderCredential[]>("/credentials"),
    [],
  );
  const [credProvider, setCredProvider] = useState<string>("alpha_vantage");
  const [credLabel, setCredLabel] = useState("default");
  const [credValue, setCredValue] = useState("");
  const [credBusy, setCredBusy] = useState(false);
  const [showCredValue, setCredValueVisible] = useState(false);
  const [copiedCred, setCopiedCred] = useState<string | null>(null);
  const [generatedApiKey, setGeneratedApiKey] = useState<string | null>(null);

  const keyInfo = KEY_TYPE_INFO[keyType];

  const saveKey = () => {
    const trimmed = apiKey.trim();
    if (!trimmed) {
      setKeyMessage("Legacy API key cleared — no value saved.");
      setStoredApiKey("");
      refetchPublic();
      return;
    }
    setStoredApiKey(trimmed);
    setKeyMessage(`Legacy API key stored locally in this browser.`);
    refetchPublic();
  };

  const handleKeyTypeChange = (newKeyType: KeyType) => {
    setKeyType(newKeyType);
    setApiKey("");
    setKeyMessage(keyInfo.hint);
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
                  placeholder={keyInfo.placeholder}
                />
                <Button onClick={saveKey}><Save className="h-3.5 w-3.5" /> Save</Button>\n                <Button\n                  variant="ghost"\n                  size="sm"\n                  onClick={() => handleKeyTypeChange(KeyType.PROVIDER)}\n                  title="Switch to Provider API Key">\n                  <ShieldCheck className="h-3.5 w-3.5" />\n                </Button>\n                <Button\n                  variant="ghost"\n                  size="sm"\n                  onClick={() => handleKeyTypeChange(KeyType.PERSONAL)}\n                  title="Switch to Personal API Key">\n                  <KeyRound className="h-3.5 w-3.5" />\n                </Button>\n                <Button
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
                {keyInfo.description}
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

      <Section title="Provider API keys (yours only)" description="Encrypted on the server under your account. Other accounts can never see or overwrite them; only a masked hint is shown.">
        <div className="space-y-3 px-4 py-3">
          <form
            className="grid gap-2 md:grid-cols-4"
            onSubmit={async (event) => {
              event.preventDefault();
              setCredBusy(true);
              setActionError(null);
              try {
                await api.post("/credentials", { provider: credProvider, label: credLabel.trim() || "default", value: credValue });
                setCopiedCred(credValue);
                setCredValue("");
                refetchCredentials();
              } catch (err) {
                setActionError(err instanceof ApiError ? err.detail : String(err));
              } finally {
                setCredBusy(false);
              }
            }}
          >
            <div>
              <Label htmlFor="cred-provider">Provider</Label>
              <Select id="cred-provider" value={credProvider} onChange={(event) => setCredProvider(event.target.value)}>
                {PROVIDERS.map((p) => <option key={p} value={p}>{p.replace(/_/g, " ")}</option>)}
              </Select>
            </div>
            <div>
              <Label htmlFor="cred-label">Label</Label>
              <Input id="cred-label" value={credLabel} maxLength={128} onChange={(event) => setCredLabel(event.target.value)} />
            </div>
            <div>
              <Label htmlFor="cred-value">API key</Label>
              <Input id="cred-value" type="text" autoComplete="off" required value={credValue} onChange={(event) => setCredValue(event.target.value)} placeholder="Enter your API key" />
            </div>
            {copiedCred && (
              <div className="flex items-center gap-2 bg-bull/5 rounded-lg border border-bull/20 p-3 mt-2">
                <div className="flex-1">
                  <p className="text-[10px] font-semibold text-muted">Your new API key:</p>
                  <div className="flex items-center gap-2 mt-1">
                    <Input value={copiedCred} readOnly className="w-full" />
                    <Button size="sm" onClick={() => { navigator.clipboard.writeText(copiedCred ?? ""); setCopiedCred(null); }}>
                      Copy
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setCopiedCred(null)}>
                      Done
                    </Button>
                  </div>
                  <p className="mt-1 text-[10px] text-muted">
                    Save this key now — it will not be shown again.
                  </p>
                </div>
              </div>
            )}
            <div className="flex items-end">
              <Button type="submit" size="sm" disabled={credBusy || !credValue.trim()}>
                <Save className="h-3.5 w-3.5" /> Save for my account
              </Button>
              <Button type="button" size="sm" variant="outline" disabled={credBusy} onClick={async () => {
                setCredBusy(true);
                setActionError(null);
                try {
                  const created = await api.post<PersonalApiKey>("/auth/api-keys", {
                    name: credLabel.trim() || "default",
                  });
                  setGeneratedApiKey(created.token ?? null);
                } catch (err) {
                  setActionError(err instanceof ApiError ? err.detail : String(err));
                } finally {
                  setCredBusy(false);
                }
              }}>
                Generate API key
              </Button>
            </div>
            {generatedApiKey && (
              <div className="flex items-center gap-2 bg-bull/5 rounded-lg border border-bull/20 p-3 mt-2">
                <div className="flex-1">
                  <p className="text-[10px] font-semibold text-muted">Your new API key:</p>
                  <div className="flex items-center gap-2 mt-1">
                    <Input value={generatedApiKey} readOnly className="w-full" />
                    <Button size="sm" onClick={() => { navigator.clipboard.writeText(generatedApiKey ?? ""); setGeneratedApiKey(null); }}>
                      Copy
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setGeneratedApiKey(null)}>
                      Done
                    </Button>
                  </div>
                  <p className="mt-1 text-[10px] text-muted">
                    Save this key now — it will not be shown again.
                  </p>
                </div>
              </div>
            )}
          </form>
          {!credentials?.length ? (
            <p className="text-xs text-muted">No provider keys saved for your account yet. Platform keys configured by the owner are never substituted into your account automatically.</p>
          ) : (
            <ul className="divide-y divide-line/50">
              {credentials.map((cred) => (
                <li key={cred.id} className="flex flex-wrap items-center gap-2 py-2 text-xs">
                  <span className="font-medium">{cred.provider.replace(/_/g, " ")}</span>
                  <span className="text-muted">{cred.label}</span>
                  <span className="mono">{cred.masked_hint}</span>
                  <Badge variant={cred.status === "active" ? "bull" : "outline"}>{cred.status}</Badge>
                  {cred.last_validated_at ? <span className="text-muted">validated {formatDateTime(cred.last_validated_at)}</span> : null}
                  <span className="ml-auto flex gap-1.5">
                    <Button size="sm" variant="ghost" disabled={credBusy} onClick={async () => { setCredBusy(true); try { await api.post(`/credentials/${cred.id}/validate`); refetchCredentials(); } catch (err) { setActionError(err instanceof ApiError ? err.detail : String(err)); } finally { setCredBusy(false); } }}>
                      Validate
                    </Button>
                    <Button size="sm" variant="danger" disabled={credBusy} onClick={async () => { setCredBusy(true); try { await api.delete(`/credentials/${cred.id}`); refetchCredentials(); } catch (err) { setActionError(err instanceof ApiError ? err.detail : String(err)); } finally { setCredBusy(false); } }}>
                      <Trash2 className="h-3.5 w-3.5" /> Delete
                    </Button>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Section>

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
