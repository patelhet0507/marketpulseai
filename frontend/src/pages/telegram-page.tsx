import { ExternalLink, Link2, Pause, Play, Send, ShieldCheck, Unlink } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api, buildQuery } from "@/lib/api";
import { useToast } from "@/components/feedback/toast";
import { useConfirm } from "@/components/feedback/modal";
import { describeError } from "@/lib/errors";
import type {
  TelegramDelivery,
  TelegramLinkCode,
  TelegramPreference,
  TelegramStatus,
  TelegramTestResult,
} from "@/lib/types";
import { formatDateTime, relativeTime, titleCase } from "@/lib/utils";

const CATEGORIES = ["market", "news", "research", "health", "briefings"] as const;
const TIMEZONES = [
  "Asia/Kolkata",
  "UTC",
  "America/New_York",
  "America/Chicago",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Hong_Kong",
  "Australia/Sydney",
];
const PRIORITIES = ["CRITICAL", "HIGH", "NORMAL", "LOW"];

function deliveryVariant(status: string) {
  if (status === "sent") return "bull" as const;
  if (status === "failed") return "critical" as const;
  if (status === "suppressed") return "warn" as const;
  return "info" as const;
}

export default function TelegramPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const { data: status, loading, error, refetch } = useApi(() => api.get<TelegramStatus>("/telegram/status"), []);
  const [deliveryStatus, setDeliveryStatus] = useState("");
  const {
    data: deliveries,
    loading: deliveriesLoading,
    error: deliveriesError,
    refetch: refetchDeliveries,
  } = useApi(
    () =>
      api.get<TelegramDelivery[]>(
        `/telegram/deliveries${buildQuery({ status: deliveryStatus || undefined, limit: 50 })}`,
      ),
    [deliveryStatus],
  );

  const [linkCode, setLinkCode] = useState<TelegramLinkCode | null>(null);
  const [verification, setVerification] = useState<{ code: string; expires_at: string; bot_username?: string | null } | null>(null);
  const [inviteNote, setInviteNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  // Preference form state, seeded once from the server values.
  const [enabled, setEnabled] = useState(true);
  const [categories, setCategories] = useState<Record<string, boolean>>({});
  const [minMove, setMinMove] = useState("5");
  const [minimumPriority, setMinimumPriority] = useState("NORMAL");
  const [quietStart, setQuietStart] = useState("");
  const [quietEnd, setQuietEnd] = useState("");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [digestFrequency, setDigestFrequency] = useState("daily");
  const [cooldown, setCooldown] = useState("60");
  const seeded = useRef(false);

  useEffect(() => {
    const prefs = status?.preferences;
    if (!prefs || seeded.current) return;
    seeded.current = true;
    setEnabled(prefs.enabled);
    setCategories(prefs.categories ?? {});
    setMinMove(String(prefs.min_price_move_pct));
    setMinimumPriority(prefs.minimum_priority);
    setQuietStart(prefs.quiet_hours_start ?? "");
    setQuietEnd(prefs.quiet_hours_end ?? "");
    setTimezone(prefs.timezone);
    setDigestFrequency(prefs.digest_frequency);
    setCooldown(String(prefs.cooldown_minutes));
  }, [status]);

  const wrap = async (fn: () => Promise<void>) => {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      await fn();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  };

  const generateCode = () =>
    wrap(async () => {
      const created = await api.post<TelegramLinkCode>("/telegram/link-code", {});
      setLinkCode(created);
    });

  const generateVerification = () =>
    wrap(async () => {
      const created = await api.post<{ code: string; expires_at: string; bot_username?: string | null }>("/telegram/verification-code", {});
      setVerification(created);
      setInviteNote(null);
    });

  const joinGroup = () =>
    wrap(async () => {
      const res = await api.post<{ delivered?: string; expires_at?: string | null; note?: string }>("/telegram/group-invite", {});
      setInviteNote(res.note || "A one-time invitation link was emailed to your registered email address.");
      setMessage(res.note || "Invitation emailed. Check your registered email address.");
      refetch();
    });

  const unlinkIdentity = () =>
    wrap(async () => {
      await api.delete("/telegram/identity");
      setVerification(null);
      setInviteNote(null);
      setMessage("Telegram identity unlinked and group access revoked.");
      toast.success("Telegram identity unlinked", "Group access has been revoked.");
      refetch();
    });

  const doUnlink = () =>
    wrap(async () => {
      await api.delete("/telegram/link");
      setLinkCode(null);
      setMessage("Telegram chat unlinked. No further notifications will be sent to it.");
      toast.success("Telegram chat unlinked", "No further notifications will be sent to this chat.");
      refetch();
    });

  const confirmUnlinkIdentity = async () => {
    const ok = await confirm.confirm({
      title: "Unlink Telegram identity?",
      description: "This revokes the verified identity and your private group access. You can reconnect and re-verify later.",
      confirmLabel: "Unlink identity",
      tone: "danger",
    });
    if (ok) await unlinkIdentity();
  };

  const confirmUnlinkChat = async () => {
    const ok = await confirm.confirm({
      title: "Unlink Telegram chat?",
      description: "MarketPulseAI will stop sending notifications to this Telegram chat. You can generate a new linking code later.",
      confirmLabel: "Unlink chat",
      tone: "danger",
    });
    if (ok) await doUnlink();
  };

  const setPaused = (paused: boolean) =>
    wrap(async () => {
      await api.post(`/telegram/${paused ? "pause" : "resume"}`, {});
      setMessage(paused ? "Telegram notifications paused." : "Telegram notifications resumed.");
      refetch();
    });

  const sendTest = () =>
    wrap(async () => {
      const result = await api.post<TelegramTestResult>("/telegram/test", {});
      setMessage(result.detail);
      refetchDeliveries();
    });

  const savePreferences = (event: React.FormEvent) => {
    event.preventDefault();
    wrap(async () => {
      const payload: Partial<TelegramPreference> = {
        enabled,
        categories,
        min_price_move_pct: Number(minMove),
        minimum_priority: minimumPriority,
        quiet_hours_start: quietStart || null,
        quiet_hours_end: quietEnd || null,
        timezone,
        digest_frequency: digestFrequency,
        cooldown_minutes: Number(cooldown),
      };
      await api.put("/telegram/preferences", payload);
      setMessage("Telegram preferences saved.");
      refetch();
    });
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-72" />
        <Skeleton className="h-40" />
        <Skeleton className="h-64" />
      </div>
    );
  }
  if (error) return <ErrorState message={error} onRetry={refetch} />;
  if (!status) return <EmptyState title="Telegram status unavailable" />;

  const timezoneOptions = Array.from(new Set([timezone, ...TIMEZONES]));

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Integrations"
        title="Telegram Intelligence Bot"
        description="Market alerts, news, AI research and briefings delivered to your linked Telegram chat. The bot token and chat ids never leave the backend."
      />

      {message ? (
        <div className="rounded-lg border border-bull/20 bg-bull/5 px-3.5 py-2 text-xs text-bull">{message}</div>
      ) : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <Section title="Connection" description={status.note}>
        <div className="flex flex-wrap items-center gap-2 px-4 py-3">
          <Badge variant={status.configured ? "bull" : "warn"}>
            bot {status.configured ? "configured" : "not configured"}
          </Badge>
          {status.configured ? (
            <Badge variant="outline">
              one common bot for all accounts{status.bot_username ? ` · @${status.bot_username}` : ""}
            </Badge>
          ) : null}
          <Badge variant={status.linked ? "live" : "outline"}>
            {status.linked ? `linked${status.username ? ` · @${status.username}` : ""}` : "not linked"}
          </Badge>
          <Badge variant="outline">mode: {titleCase(status.mode)}</Badge>
          {status.preferences?.paused ? <Badge variant="demo">paused</Badge> : null}
          {status.last_seen_at ? (
            <span className="text-[11px] text-muted">bot last saw this chat {relativeTime(status.last_seen_at)}</span>
          ) : null}
          <div className="ml-auto flex flex-wrap gap-1.5">
            {status.preferences?.paused ? (
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => setPaused(false)}>
                <Play className="h-3.5 w-3.5" /> Resume
              </Button>
            ) : (
              <Button size="sm" variant="secondary" disabled={busy || !status.linked} onClick={() => setPaused(true)}>
                <Pause className="h-3.5 w-3.5" /> Pause
              </Button>
            )}
            <Button
              size="sm"
              variant="secondary"
              disabled={busy || !status.configured || !status.linked}
              title={!status.configured ? "Bot is not configured on the server (TELEGRAM_BOT_TOKEN unset)" : !status.linked ? "Link this account to the bot first (generate a code below)" : "Send a test message to your linked chat"}
              onClick={sendTest}
            >
              <Send className="h-3.5 w-3.5" /> Send test message
            </Button>
          </div>
        </div>
        {!status.configured ? (
          <p className="border-t border-line/60 px-4 py-2 text-[11px] leading-5 text-muted">
            Server setup pending: create a bot with @BotFather in Telegram, then set{" "}
            <span className="mono">TELEGRAM_BOT_TOKEN</span> (and a webhook secret) in the backend environment and
            restart. See <span className="mono">docs/TELEGRAM_BOT_SETUP.md</span>. Never paste the token into code or this page.
          </p>
        ) : null}
      </Section>

      <Section title="Link your Telegram account" description="Short-lived, single-use code. Knowing your username is never enough to link.">
        <div className="space-y-3 px-4 py-3">
          <ol className="list-decimal space-y-1 pl-5 text-xs leading-5 text-muted">
            <li>There is one common bot for every account — you do not set up a bot per account.</li>
            <li>Generate a linking code here, then tap <span className="text-ink">Connect in Telegram</span> (or send <span className="mono text-ink">/link CODE</span> to the bot) within 10 minutes. The same Telegram chat may link to several accounts.</li>
            <li>Only chats linked to your account receive your notifications. Use /unlink in Telegram or the button below to disconnect.</li>
          </ol>
          {linkCode ? (
            <div className="rounded-lg border border-accent/30 bg-accent/5 px-3.5 py-3">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">Your one-time linking code</p>
              <p className="mono mt-1 text-xl font-semibold tracking-widest text-ink">{linkCode.code}</p>
              <p className="mt-1 text-[11px] text-muted">
                Expires {formatDateTime(linkCode.expires_at)} · single use · never share it
              </p>
              {status.bot_username ? (
                <a
                  href={`https://t.me/${status.bot_username}?start=${linkCode.code}`}
                  target="_blank"
                  rel="noreferrer"
                  className={buttonVariants({ size: "sm" }) + " mt-2.5"}
                >
                  <ExternalLink className="h-3.5 w-3.5" /> Connect in Telegram (one tap)
                </a>
              ) : null}
            </div>
          ) : null}
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" disabled={busy || !status.configured} onClick={generateCode}>
              <Link2 className="h-3.5 w-3.5" /> Generate linking code
            </Button>
            {status.linked ? (
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void confirmUnlinkChat()}>
                <Unlink className="h-3.5 w-3.5" /> Unlink chat
              </Button>
            ) : null}
          </div>
        </div>
      </Section>

      <Section title="Telegram verification & group access" description="Verify your own Telegram identity, then join the one private MarketPulseAI group. Notifications are community-wide; your account data stays private.">
        <div className="space-y-3 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={status.identity_verified ? "bull" : "outline"}>
              {status.identity_verified ? `verified · ${status.verified_telegram_id_masked ?? "telegram connected"}` : "not connected"}
            </Badge>
            {status.identity_verified ? (
              <Badge variant={status.membership_status === "joined" ? "live" : "outline"}>
                group: {status.membership_status ?? "not invited"}
              </Badge>
            ) : null}
          </div>

          {!status.identity_verified ? (
            <>
              <ol className="list-decimal space-y-1 pl-5 text-xs leading-5 text-muted">
                <li>Generate your one-time verification code below (valid 5 minutes).</li>
                <li>Open the official MarketPulseAI bot{status.bot_username ? <> (<span className="mono text-ink">@{status.bot_username}</span>)</> : null} and press Start.</li>
                <li>Send the code PERSONALLY to the bot{verification ? <> — or tap Connect below</> : null}. The bot binds your Telegram ID to this account.</li>
              </ol>
              {verification ? (
                <div className="rounded-lg border border-accent/30 bg-accent/5 px-3.5 py-3">
                  <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">Your verification code</p>
                  <p className="mono mt-1 text-xl font-semibold tracking-widest text-ink">{verification.code}</p>
                  <p className="mt-1 text-[11px] text-muted">Expires {formatDateTime(verification.expires_at)} · single use · send it only to the bot</p>
                  {verification.bot_username ? (
                    <a
                      href={`https://t.me/${verification.bot_username}?start=${verification.code}`}
                      target="_blank"
                      rel="noreferrer"
                      className={buttonVariants({ size: "sm" }) + " mt-2.5"}
                    >
                      <ExternalLink className="h-3.5 w-3.5" /> Open bot & verify (one tap)
                    </a>
                  ) : null}
                </div>
              ) : null}
              <Button size="sm" disabled={busy || !status.configured} onClick={generateVerification}>
                <Link2 className="h-3.5 w-3.5" /> {verification ? "Generate a new code" : "Connect Telegram"}
              </Button>
            </>
          ) : (
            <div className="space-y-2">
              <p className="text-xs leading-5 text-muted">
                Your Telegram identity is verified for this account. Membership is separate: a one-time, 10-minute
                invitation link is emailed to your registered MarketPulseAI email address. Open it with this verified
                Telegram account; forwarded links are rejected and cannot admit anyone else.
              </p>
              {status.membership_status === "joined" ? (
                <Badge variant="live">Group member — you receive the common notification stream</Badge>
              ) : (
                <Button size="sm" disabled={busy || !status.configured} onClick={joinGroup}>
                  <Send className="h-3.5 w-3.5" /> {status.membership_status === "invited" ? "Email me a fresh invitation" : "Email me a group invitation"}
                </Button>
              )}
              {inviteNote ? (
                <p className="text-xs text-bull">{inviteNote}</p>
              ) : null}
              <p className="text-[11px] leading-5 text-muted">
                Didn&apos;t receive it? Check spam and SMTP configuration, then request a fresh invitation. Requesting a fresh invitation invalidates the previous link.
              </p>
              <div>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => void confirmUnlinkIdentity()}>
                  Unlink my Telegram identity
                </Button>
              </div>
            </div>
          )}
        </div>
      </Section>

      <Section title="Notification preferences" description="Stored per account. CRITICAL alerts always bypass quiet hours; everything else respects pause and quiet hours.">
        <form onSubmit={savePreferences} className="space-y-4 px-4 py-3">
          <label className="flex items-center gap-2 text-xs text-ink">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(event) => setEnabled(event.target.checked)}
              className="h-4 w-4 rounded accent-[#4f8cff]"
            />
            Telegram notifications enabled
          </label>

          <div>
            <p className="mb-1.5 text-[11px] font-medium text-muted">Categories</p>
            <div className="flex flex-wrap gap-3">
              {CATEGORIES.map((category) => (
                <label key={category} className="flex items-center gap-1.5 text-xs text-ink">
                  <input
                    type="checkbox"
                    checked={categories[category] !== false}
                    onChange={(event) =>
                      setCategories((prev) => ({ ...prev, [category]: event.target.checked }))
                    }
                    className="h-4 w-4 rounded accent-[#4f8cff]"
                  />
                  {titleCase(category)}
                </label>
              ))}
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <Label htmlFor="tg-min-move">Minimum price move (%)</Label>
              <Input
                id="tg-min-move"
                type="number"
                min={0}
                max={100}
                step={0.5}
                value={minMove}
                onChange={(event) => setMinMove(event.target.value)}
                className="mt-1"
              />
              <p className="mt-1 text-[10px] leading-4 text-muted">Watched-instrument alerts fire at or above this stored-bar move.</p>
            </div>
            <div>
              <Label htmlFor="tg-priority">Minimum priority</Label>
              <Select id="tg-priority" value={minimumPriority} onChange={(event) => setMinimumPriority(event.target.value)} className="mt-1">
                {PRIORITIES.map((priority) => (
                  <option key={priority} value={priority}>{priority}</option>
                ))}
              </Select>
            </div>
            <div>
              <Label htmlFor="tg-cooldown">Cooldown (minutes)</Label>
              <Input
                id="tg-cooldown"
                type="number"
                min={0}
                max={10080}
                value={cooldown}
                onChange={(event) => setCooldown(event.target.value)}
                className="mt-1"
              />
              <p className="mt-1 text-[10px] leading-4 text-muted">Same instrument + category repeats are suppressed inside this window.</p>
            </div>
            <div>
              <Label htmlFor="tg-quiet-start">Quiet hours start</Label>
              <Input id="tg-quiet-start" type="time" value={quietStart} onChange={(event) => setQuietStart(event.target.value)} className="mt-1" />
            </div>
            <div>
              <Label htmlFor="tg-quiet-end">Quiet hours end</Label>
              <Input id="tg-quiet-end" type="time" value={quietEnd} onChange={(event) => setQuietEnd(event.target.value)} className="mt-1" />
              <p className="mt-1 text-[10px] leading-4 text-muted">Leave both empty for no quiet hours. Overnight windows (22:00 → 07:00) work.</p>
            </div>
            <div>
              <Label htmlFor="tg-timezone">Timezone</Label>
              <Select id="tg-timezone" value={timezone} onChange={(event) => setTimezone(event.target.value)} className="mt-1">
                {timezoneOptions.map((zone) => (
                  <option key={zone} value={zone}>{zone}</option>
                ))}
              </Select>
            </div>
            <div>
              <Label htmlFor="tg-digest">Digest frequency</Label>
              <Select id="tg-digest" value={digestFrequency} onChange={(event) => setDigestFrequency(event.target.value)} className="mt-1">
                <option value="off">Off</option>
                <option value="daily">Daily digest</option>
                <option value="weekly">Weekly digest (Monday)</option>
              </Select>
              <p className="mt-1 text-[10px] leading-4 text-muted">India/US close summaries are included when stored data exists.</p>
            </div>
          </div>

          <Button type="submit" size="sm" disabled={busy}>
            <ShieldCheck className="h-3.5 w-3.5" /> Save preferences
          </Button>
        </form>
      </Section>

      <Section
        title="Delivery history"
        description="Every queued, sent, failed and suppressed Telegram delivery for your account."
        action={
          <Select
            value={deliveryStatus}
            aria-label="Filter deliveries by status"
            onChange={(event) => setDeliveryStatus(event.target.value)}
            className="h-8 w-auto text-xs"
          >
            <option value="">All statuses</option>
            {["pending", "sent", "failed", "suppressed"].map((value) => (
              <option key={value} value={value}>{titleCase(value)}</option>
            ))}
          </Select>
        }
      >
        {deliveriesError ? (
          <ErrorState message={deliveriesError} onRetry={refetchDeliveries} />
        ) : deliveriesLoading ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-9" />
            ))}
          </div>
        ) : !deliveries || deliveries.length === 0 ? (
          <EmptyState title="No deliveries yet" description="Alerts appear here once your chat is linked and events occur." />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Title</TableHead>
                <TableHead>Category</TableHead>
                <TableHead>Priority</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Attempts</TableHead>
                <TableHead>Scheduled / sent</TableHead>
                <TableHead>Error</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {deliveries.map((delivery) => (
                <TableRow key={delivery.id}>
                  <TableCell className="max-w-[300px]">
                    <span className="block truncate text-xs font-medium">{delivery.title}</span>
                    <span className="block truncate text-[10px] text-muted">{delivery.body}</span>
                  </TableCell>
                  <TableCell><Badge variant="outline">{delivery.category}</Badge></TableCell>
                  <TableCell className="text-xs">{delivery.priority}</TableCell>
                  <TableCell><Badge variant={deliveryVariant(delivery.status)}>{delivery.status}</Badge></TableCell>
                  <TableCell className="mono text-xs">{delivery.attempts}</TableCell>
                  <TableCell className="text-[10px] leading-4 text-muted">
                    {formatDateTime(delivery.scheduled_for)}
                    {delivery.sent_at ? <span className="block">sent {formatDateTime(delivery.sent_at)}</span> : null}
                  </TableCell>
                  <TableCell className="max-w-[220px]">
                    {delivery.last_error ? (
                      <span className="block truncate text-[10px] text-bear/80" title={delivery.last_error}>
                        {delivery.last_error}
                      </span>
                    ) : (
                      <span className="text-[10px] text-muted">—</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <Card className="px-4 py-3 text-[11px] leading-5 text-muted">
        Telegram messages label observed facts, model predictions (uncalibrated unless marked) and data-quality notes
        separately. Market alerts use stored daily bars from configured providers - they are delayed or imported,
        never real-time claims, and never trade instructions.
      </Card>
    </div>
  );
}
