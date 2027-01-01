import { BellRing, CheckCheck, RefreshCw, Send, Volume2 } from "lucide-react";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { PriorityBadge, StatusBadge } from "@/components/common/domain-badges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/useApi";
import { ApiError, api, buildQuery } from "@/lib/api";
import { useToast } from "@/components/feedback/toast";
import { useConfirm } from "@/components/feedback/modal";
import { describeError } from "@/lib/errors";
import { IMPACT_OPTIONS, PRIORITY_OPTIONS } from "@/lib/constants";
import { enablePushNotifications, fcmConfigured, notificationPermission, pushSupported, registerServiceWorker, revokePushDevice } from "@/lib/push";
import type { NotificationItem, NotificationThresholds, Page, PushDevice } from "@/lib/types";
import { formatDateTime, relativeTime } from "@/lib/utils";

const PAGE_SIZE = 20;

export default function NotificationsPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const [offset, setOffset] = useState(0);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [form, setForm] = useState<NotificationThresholds | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [markingAll, setMarkingAll] = useState(false);
  const [permission, setPermission] = useState(notificationPermission());

  const { data, loading, error, refetch } = useApi(
    () => api.get<Page<NotificationItem>>(`/notifications${buildQuery({ limit: PAGE_SIZE, offset, unread_only: unreadOnly })}`),
    [offset, unreadOnly],
  );
  const { data: prefs, refetch: refetchPrefs } = useApi(
    () => api.get<NotificationThresholds>("/notifications/preferences"),
    [],
  );
  const { data: pushConfig } = useApi(
    () => api.get<{ push_server_enabled: boolean; push_status: string }>("/settings/public"),
    [],
  );
  const { data: devices, refetch: refetchDevices } = useApi(
    () => api.get<PushDevice[]>("/settings/push-devices"),
    [],
  );

  useEffect(() => {
    if (prefs) setForm(prefs);
  }, [prefs]);

  const savePreferences = async () => {
    if (!form) return;
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      await api.put("/notifications/preferences", form);
      setMessage("Notification preferences saved.");
      refetchPrefs();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  };

  const enablePush = async () => {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await enablePushNotifications(Boolean(pushConfig?.push_server_enabled));
      setPermission(notificationPermission());
      if (result.ok) {
        setMessage(result.reason);
        refetchDevices();
      } else setActionError(result.reason);
    } finally {
      setBusy(false);
    }
  };

  const revokeDevice = async (device: PushDevice) => {
    const ok = await confirm.confirm({
      title: "Revoke this push device?",
      description: `“${device.device_label || device.platform}” will stop receiving push notifications. You can re-enable it from this device later.`,
      confirmLabel: "Revoke device",
      tone: "danger",
    });
    if (!ok) return;
    setBusy(true);
    setActionError(null);
    try {
      await revokePushDevice(device.id);
      const label = device.device_label || device.platform;
      setMessage(`Push subscription revoked for ${label}.`);
      toast.success("Push device revoked", label);
      refetchDevices();
    } catch (err) {
      const d = describeError(err, { area: "settings" });
      setActionError(d.message);
      toast.error(d.title, d.message);
    } finally {
      setBusy(false);
    }
  };

  const markRead = async (id: string) => {
    try {
      await api.post(`/notifications/${id}/read`);
      refetch();
    } catch (err) {
      const d = describeError(err, { area: "general" });
      toast.error("Could not mark as read", d.message);
    }
  };

  const markAllRead = async () => {
    if (markingAll) return;
    setMarkingAll(true);
    try {
      await api.post("/notifications/read-all");
      await refetch();
      toast.success("All notifications marked as read.");
    } catch (err) {
      const d = describeError(err, { area: "general" });
      toast.error(d.title, d.message);
    } finally {
      setMarkingAll(false);
    }
  };

  const dispatchPending = async () => {
    setActionError(null);
    try {
      const result = await api.post<{ attempted: number; sent: number }>("/notifications/dispatch-pending");
      setMessage(`Push dispatch: ${result.sent} sent of ${result.attempted} pending.`);
      refetch();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    }
  };

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Alerting"
        title="Notifications"
        description="Prioritised alerts with quiet hours and deduplication. Push delivery requires FCM configuration; in-app history always works."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={refetch}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
            <Button variant="secondary" size="sm" onClick={() => void markAllRead()} disabled={markingAll}>
              <CheckCheck className="h-3.5 w-3.5" /> {markingAll ? "Updating…" : "Mark all read"}
            </Button>
          </>
        }
      />

      {message ? <div className="rounded-lg border border-bull/20 bg-bull/5 px-3.5 py-2 text-xs text-bull">{message}</div> : null}
      {actionError ? <ErrorState message={actionError} /> : null}

      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Volume2 className="h-4 w-4 text-accent" /> Alert thresholds &amp; quiet hours</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {!form ? (
              <Skeleton className="h-40" />
            ) : (
              <>
                <div className="grid gap-3 sm:grid-cols-3">
                  <div>
                    <Label htmlFor="min-priority">Minimum priority</Label>
                    <Select id="min-priority" value={form.min_priority} onChange={(e) => setForm({ ...form, min_priority: e.target.value })} className="mt-1">
                      {PRIORITY_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
                    </Select>
                  </div>
                  <div>
                    <Label htmlFor="min-impact">Minimum impact</Label>
                    <Select id="min-impact" value={form.min_impact} onChange={(e) => setForm({ ...form, min_impact: e.target.value })} className="mt-1">
                      {IMPACT_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
                    </Select>
                  </div>
                  <div>
                    <Label htmlFor="min-confidence">Minimum confidence</Label>
                    <Input id="min-confidence" type="number" step="0.05" min={0} max={1} value={form.min_confidence} onChange={(e) => setForm({ ...form, min_confidence: Number(e.target.value) })} className="mt-1" />
                  </div>
                  <div>
                    <Label htmlFor="quiet-start">Quiet hours start</Label>
                    <Input id="quiet-start" type="time" value={form.quiet_hours_start ?? ""} onChange={(e) => setForm({ ...form, quiet_hours_start: e.target.value || null })} className="mt-1" />
                  </div>
                  <div>
                    <Label htmlFor="quiet-end">Quiet hours end</Label>
                    <Input id="quiet-end" type="time" value={form.quiet_hours_end ?? ""} onChange={(e) => setForm({ ...form, quiet_hours_end: e.target.value || null })} className="mt-1" />
                  </div>
                  <div>
                    <Label htmlFor="timezone">Timezone</Label>
                    <Input id="timezone" value={form.timezone} onChange={(e) => setForm({ ...form, timezone: e.target.value })} className="mt-1" />
                  </div>
                </div>
                <fieldset className="grid gap-1 border-t border-line/60 pt-3 text-xs sm:grid-cols-2">
                  <legend className="px-1 text-[10px] font-semibold uppercase tracking-wide text-muted">Notification categories</legend>
                  {[
                    ["notify_on_watchlist_events", "New event affects a watchlisted instrument"],
                    ["notify_on_high_relevance", "High-relevance event mapping"],
                    ["notify_on_verified_high_impact", "Verified mapping with high-impact model output"],
                    ["notify_on_new_predictions", "New model prediction"],
                    ["notify_on_prediction_outcomes", "Prediction outcome available"],
                    ["notify_on_provider_warnings", "Provider or ingestion warning"],
                    ["notify_on_data_quality_warnings", "Rejected or suspect price data"],
                    ["notify_on_model_disagreement", "Strong disagreement across models"],
                    ["notify_demo_events", "Allow notifications from demo/synthetic records"],
                  ].map(([key, label]) => (
                    <label key={key} className="flex min-h-11 items-center gap-2 rounded-md px-2 text-muted">
                      <input type="checkbox" className="h-4 w-4 accent-accent" checked={Boolean(form[key as keyof NotificationThresholds])} onChange={(event) => setForm({ ...form, [key]: event.target.checked })} />
                      {label}
                    </label>
                  ))}
                </fieldset>
                <div className="flex flex-wrap items-center gap-2 border-t border-line/60 pt-3 text-xs text-muted">
                  <label className="flex min-h-11 items-center gap-2 rounded-md px-2">
                    <input type="checkbox" className="h-4 w-4 accent-accent" checked={form.push_enabled} onChange={(event) => setForm({ ...form, push_enabled: event.target.checked })} />
                    Request push channel (currently {pushConfig?.push_status ?? "checking"})
                  </label>
                  {!pushConfig?.push_server_enabled || !fcmConfigured() ? <Badge variant="outline">PUSH_NOT_CONFIGURED</Badge> : null}
                </div>
                <Button size="sm" onClick={savePreferences} disabled={busy}>Save preferences</Button>
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><BellRing className="h-4 w-4 text-accent" /> Browser push</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-muted">Permission</span>
              <Badge variant={permission === "granted" ? "bull" : permission === "denied" ? "bear" : "outline"}>{permission}</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted">FCM delivery</span>
              <Badge variant={pushConfig?.push_server_enabled && fcmConfigured() ? "bull" : "outline"}>{pushConfig?.push_server_enabled && fcmConfigured() ? "configured" : "PUSH_NOT_CONFIGURED"}</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted">Service worker support</span>
              <Badge variant={pushSupported() ? "bull" : "outline"}>{pushSupported() ? "yes" : "no"}</Badge>
            </div>
            <p className="text-[10px] leading-4 text-muted">
              Push needs a Firebase web config in the frontend, a VAPID key, and FCM credentials on the backend.
              Without them, alerts remain in this in-app history.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" onClick={enablePush} disabled={busy || !pushSupported() || !fcmConfigured() || !pushConfig?.push_server_enabled}>
                Enable push
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={async () => {
                  const reg = await registerServiceWorker();
                  if (reg) toast.success("App worker registered", "Background notifications support is ready.");
                  else toast.info("Service worker unavailable", "This browser or context does not support service workers.");
                }}
              >
                Register app worker
              </Button>
            </div>
            <div className="border-t border-line/60 pt-3">
              <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted">Registered devices</p>
              {!devices?.length ? <p className="text-[10px] text-muted">No push devices registered.</p> : devices.map((device) => (
                <div key={device.id} className="flex min-h-11 items-center justify-between gap-2 border-b border-line/40 py-1">
                  <span className="min-w-0 truncate">{device.device_label || device.platform} · {device.registered_at ? relativeTime(device.registered_at) : "date unavailable"}</span>
                  <Button size="sm" variant="ghost" disabled={busy} onClick={() => revokeDevice(device)}>Revoke</Button>
                </div>
              ))}
            </div>
            {pushConfig?.push_server_enabled ? <Button size="sm" variant="outline" onClick={dispatchPending} className="w-full">
              <Send className="h-3.5 w-3.5" /> Dispatch pending push
            </Button> : null}
          </CardContent>
        </Card>
      </div>

      <Section
        title="Notification history"
        description="Every alert is stored, including suppressed ones (quiet hours or below threshold)."
        action={
          <label className="inline-flex items-center gap-2 text-[11px] text-muted">
            <input type="checkbox" className="accent-accent" checked={unreadOnly} onChange={(e) => { setUnreadOnly(e.target.checked); setOffset(0); }} />
            Unread only
          </label>
        }
      >
        {error ? (
          <ErrorState message={error} onRetry={refetch} />
        ) : loading ? (
          <div className="space-y-2 p-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div>
        ) : !data || data.items.length === 0 ? (
          <EmptyState title="No notifications" description="Alerts are created only for events that pass the configured thresholds." />
        ) : (
          <>
            <ul className="divide-y divide-line/50">
              {data.items.map((notification) => (
                <li key={notification.id} className={`px-4 py-3 ${notification.read_at ? "opacity-70" : ""}`}>
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <PriorityBadge priority={notification.priority} />
                        <StatusBadge status={notification.status} />
                        <Badge variant="outline">{notification.channel}</Badge>
                        <span className="text-[10px] text-muted">{relativeTime(notification.created_at)}</span>
                      </div>
                      <p className="mt-1 text-xs font-medium leading-5">{notification.title}</p>
                      <p className="text-[11px] text-muted">{notification.body}</p>
                      <p className="mt-0.5 text-[9px] text-muted/70">{formatDateTime(notification.created_at)}</p>
                    </div>
                    {!notification.read_at ? (
                      <Button size="sm" variant="ghost" onClick={() => markRead(notification.id)}>Mark read</Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
            <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        )}
      </Section>
    </div>
  );
}
