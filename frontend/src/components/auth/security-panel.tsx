import { BellRing, KeyRound, Lock, Mail, RefreshCw, Shield, Trash2, Users } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useToast } from "@/components/feedback/toast";
import { useConfirm } from "@/components/feedback/modal";
import { describeError } from "@/lib/errors";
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
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { EmailNotificationSettings, PersonalApiKey, Role, UserProfile, UserSessionInfo } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

const KEY_SCOPES = ["read", "research", "app:read", "app:write", "admin"] as const;
const ROLES: Role[] = ["VIEWER", "RESEARCHER", "ADMIN", "OWNER"];
const EMAIL_EVENT_LABELS: Record<string, string> = {
  login: "Sign-in alerts (every login)",
  registration: "Registration welcome + unique API key",
  api_key_created: "API key created (key included)",
  api_key_rotated: "API key rotated (new key included)",
  api_key_revoked: "API key revoked",
  password_changed: "Password changed",
  password_reset_requested: "Password reset requested (notifiers only)",
  password_reset_completed: "Password reset completed",
};

export function SecurityPanel() {
  const { user, permissions, role, hasPermission, updateProfile } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [, forceRender] = useState(0);
  const [name, setName] = useState(user?.display_name ?? "");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [keyName, setKeyName] = useState("");
  const [keyScope, setKeyScope] = useState<(typeof KEY_SCOPES)[number]>("read");
  const [keyDays, setKeyDays] = useState(30);
  const [oneTimeSecret, setOneTimeSecret] = useState<string | null>(null);
  const [oneTimeSecretCopied, setOneTimeSecretCopied] = useState(false);
  const [newUser, setNewUser] = useState({ email: "", display_name: "", password: "", role: "VIEWER" as Role });

  const sessions = useApi(() => api.get<UserSessionInfo[]>("/auth/sessions"), []);
  const keys = useApi(() => api.get<PersonalApiKey[]>("/auth/api-keys"), []);
  const users = useApi(() => api.get<UserProfile[]>("/auth/users"), []);
  const emailPrefs = useApi(() => api.get<EmailNotificationSettings>("/auth/email-notifications"), []);
  const [emailEvents, setEmailEvents] = useState<Record<string, boolean>>({});
  const [notifiers, setNotifiers] = useState<string[]>([]);
  const [newNotifier, setNewNotifier] = useState("");

  useEffect(() => {
    if (emailPrefs.data) {
      setEmailEvents(emailPrefs.data.events);
      setNotifiers(emailPrefs.data.notifier_emails);
    }
  }, [emailPrefs.data]);

  const wrap = async (action: () => Promise<void>, event?: FormEvent) => {
    // Forms must never perform a native submit: that reloads the page at the
    // current URL (which static hosts answer with a 404).
    event?.preventDefault();
    // Prevent double-submit / double-click firing the same mutation twice.
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (err) {
      const d = describeError(err, { area: "settings" });
      setError(d.message);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  /** Run a mutation after an explicit confirmation; toast the outcome. */
  const confirmed = async (options: {
    title: string;
    description: string;
    confirmLabel?: string;
    tone?: "danger" | "warning" | "primary" | "info";
    success: string;
    run: () => Promise<unknown>;
  }) => {
    const ok = await confirm.confirm({
      title: options.title,
      description: options.description,
      confirmLabel: options.confirmLabel,
      tone: options.tone ?? "danger",
    });
    if (!ok) return;
    await wrap(async () => {
      await options.run();
      toast.success(options.success);
    });
  };

  if (!user) {
    return (
      <Section title="Account & security" description="Sign in to manage your profile, sessions and credentials.">
        <EmptyState title="No active account" />
      </Section>
    );
  }

  return (
    <Section title="Account & security" description="Profile, active sessions, personal API keys and role-based access.">
      {error ? <div className="mb-3"><ErrorState message={error} /></div> : null}
      {notice ? <p className="mb-3 rounded-lg border border-bull/30 bg-bull/10 px-3 py-2 text-xs text-bull">{notice}</p> : null}
      {oneTimeSecret ? (
        <div className="mb-3 rounded-lg border border-accent/40 bg-accent/10 px-3 py-2 text-xs">
          <p className="font-medium text-ink">One-time secret — copy it now; it will not be shown again</p>
          <code className="mono mt-1 block break-all text-ink">{oneTimeSecret}</code>
          <div className="mt-1 flex gap-1">
            <Button
              size="sm"
              onClick={async () => {
                await navigator.clipboard.writeText(oneTimeSecret);
                setOneTimeSecretCopied(true);
              }}
            >
              {oneTimeSecretCopied ? "Copied" : "Copy"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => { setOneTimeSecret(null); setOneTimeSecretCopied(false); }}>Dismiss</Button>
          </div>
        </div>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Shield className="h-4 w-4 text-accent" /> Profile & role</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-muted">Email</span><span>{user.email}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted">Role</span><Badge variant="bull">{role}</Badge>
            </div>
            <div>
              <Label htmlFor="profile-name">Display name</Label>
              <div className="mt-1 flex gap-2">
                <Input id="profile-name" value={name} onChange={(e) => setName(e.target.value)} />
                <Button size="sm" onClick={() => wrap(async () => {
                  await updateProfile(name);
                  setNotice("Profile updated.");
                })}>Save</Button>
              </div>
            </div>
            <div>
              <p className="mb-1 text-muted">Effective permissions ({permissions.length})</p>
              <div className="flex flex-wrap gap-1">
                {permissions.map((p) => <Badge key={p} variant="outline">{p}</Badge>)}
              </div>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Lock className="h-4 w-4 text-bull" /> Change password</CardTitle>
          </CardHeader>
          <CardContent>
            <form className="space-y-3" onSubmit={(e: FormEvent) => wrap(async () => {
              await api.post("/auth/change-password", { current_password: currentPassword, new_password: newPassword });
              setCurrentPassword("");
              setNewPassword("");
              setNotice("Password changed; all active sessions were revoked. Please sign in again.");
            }, e)}>
              <div>
                <Label htmlFor="cur-pw">Current password</Label>
                <Input id="cur-pw" type="password" autoComplete="current-password" required value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} />
              </div>
              <div>
                <Label htmlFor="new-pw">New password</Label>
                <Input id="new-pw" type="password" autoComplete="new-password" required minLength={12} value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
                <p className="mt-1 text-[10px] text-muted">12+ characters with uppercase, lowercase and a digit.</p>
              </div>
              <Button type="submit" size="sm">Update password</Button>
            </form>
          </CardContent>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center justify-between">
              <span>Active sessions</span>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void confirmed({
                title: "Revoke all sessions?",
                description: "Every signed-in device — including this one — will be logged out immediately. You will need to sign in again.",
                confirmLabel: "Revoke all sessions",
                success: "All sessions revoked. Please sign in again.",
                run: async () => {
                  await api.delete("/auth/sessions");
                  await sessions.refetch();
                },
              })}>Revoke all</Button>
            </CardTitle>
          </CardHeader>
          <CardContent>
            {sessions.loading ? <Skeleton className="h-24" /> : !sessions.data || sessions.data.length === 0 ? (
              <EmptyState title="No active sessions" />
            ) : (
              <ul className="divide-y divide-line/50 text-xs">
                {sessions.data.map((s) => (
                  <li key={s.id} className="flex items-center justify-between gap-2 py-2">
                    <div className="min-w-0">
                      <p className="truncate">{s.user_agent || "Unknown client"} {s.is_current ? <Badge variant="bull">current</Badge> : null}</p>
                      <p className="text-[10px] text-muted">{s.ip_address ?? "—"} · expires {formatDateTime(s.expires_at)}</p>
                    </div>
                    <Button size="sm" variant="ghost" aria-label="Revoke session" disabled={busy} onClick={() => void confirmed({
                      title: "Revoke this session?",
                      description: "That device will be signed out immediately.",
                      confirmLabel: "Revoke session",
                      success: "Session revoked.",
                      run: async () => {
                        await api.delete(`/auth/sessions/${s.id}`);
                        await sessions.refetch();
                      },
                    })}><Trash2 className="h-3.5 w-3.5" /></Button>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><KeyRound className="h-4 w-4 text-accent" /> Personal API keys</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {hasPermission("api_keys:manage") ? (
              <form className="grid gap-2 sm:grid-cols-3" onSubmit={(e: FormEvent) => wrap(async () => {
                const created = await api.post<PersonalApiKey>("/auth/api-keys", {
                  name: keyName, scopes: [keyScope], expires_in_days: keyDays,
                });
                setOneTimeSecret(created.token ?? null);
                setKeyName("");
                keys.refetch();
              }, e)}>
                <Input placeholder="Key name" aria-label="API key name" required minLength={2} value={keyName} onChange={(e) => setKeyName(e.target.value)} />
                <Select aria-label="API key scope" value={keyScope} onChange={(e) => setKeyScope(e.target.value as (typeof KEY_SCOPES)[number])}>
                  {KEY_SCOPES.map((s) => <option key={s} value={s}>{s}</option>)}
                </Select>
                <div className="flex gap-1">
                  <Input type="number" aria-label="Key expiry in days" min={1} max={365} value={keyDays} onChange={(e) => setKeyDays(Number(e.target.value))} />
                  <Button type="submit" size="sm">Create</Button>
                </div>
              </form>
            ) : <p className="text-[11px] text-muted">Your role cannot create API keys.</p>}

            {keys.loading ? <Skeleton className="h-24" /> : !keys.data || keys.data.length === 0 ? (
              <EmptyState title="No personal API keys" />
            ) : (
              <ul className="divide-y divide-line/50 text-xs">
                {keys.data.map((k) => (
                  <li key={k.id} className="flex items-center justify-between gap-2 py-2">
                    <div className="min-w-0">
                      <p className="font-medium">{k.name} <span className="mono text-muted">{k.prefix}…</span></p>
                      <p className="text-[10px] text-muted">
                        {k.scopes.join(", ")} · {k.revoked ? "revoked" : "active"}
                        {k.expires_at ? ` · expires ${formatDateTime(k.expires_at)}` : ""}
                      </p>
                    </div>
                    <div className="flex gap-1">
                      <Button size="sm" variant="ghost" title="Rotate" aria-label={`Rotate API key ${k.name}`} disabled={busy} onClick={() => void confirmed({
                        title: `Rotate API key “${k.name}”?`,
                        description: "The current key stops working immediately. A new key will be shown once — copy it before closing the panel.",
                        confirmLabel: "Rotate key",
                        tone: "warning",
                        success: "API key rotated. Copy the new key now.",
                        run: async () => {
                          const rotated = await api.post<PersonalApiKey>(`/auth/api-keys/${k.id}/rotate`);
                          setOneTimeSecret(rotated.token ?? null);
                          await keys.refetch();
                        },
                      })}><RefreshCw className="h-3.5 w-3.5" /></Button>
                      <Button size="sm" variant="ghost" title="Revoke" aria-label={`Revoke API key ${k.name}`} disabled={busy} onClick={() => void confirmed({
                        title: `Revoke API key “${k.name}”?`,
                        description: "Any integration using this key will lose access immediately. This cannot be undone.",
                        confirmLabel: "Revoke key",
                        success: "API key revoked.",
                        run: async () => {
                          await api.delete(`/auth/api-keys/${k.id}`);
                          await keys.refetch();
                        },
                      })}><Trash2 className="h-3.5 w-3.5" /></Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><BellRing className="h-4 w-4 text-accent" /> Email notifications</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-xs">
          {emailPrefs.data && !emailPrefs.data.email_configured ? (
            <p className="rounded-lg border border-accent/40 bg-accent/10 px-3 py-2">
              SMTP is not configured on the server (set <span className="mono">SMTP_HOST</span>, <span className="mono">SMTP_USER</span>, <span className="mono">SMTP_PASSWORD</span>, <span className="mono">SMTP_FROM</span> on the backend). You can still save preferences.
            </p>
          ) : null}
          <div className="grid gap-2 sm:grid-cols-2">
            {Object.entries(EMAIL_EVENT_LABELS).map(([event, label]) => (
              <label key={event} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-accent"
                  checked={Boolean(emailEvents[event])}
                  onChange={(e) => setEmailEvents((prev) => ({ ...prev, [event]: e.target.checked }))}
                />
                <span>{label}</span>
              </label>
            ))}
          </div>

          <div>
            <p className="mb-1.5 text-muted">Extra notifier emails — these addresses also receive every enabled notification above.</p>
            {notifiers.length ? (
              <ul className="mb-2 space-y-1">
                {notifiers.map((email) => (
                  <li key={email} className="flex items-center gap-2">
                    <Mail className="h-3.5 w-3.5 text-muted" />
                    <span className="mono">{email}</span>
                    <Button size="sm" variant="ghost" onClick={() => setNotifiers((prev) => prev.filter((n) => n !== email))}>Remove</Button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mb-2 text-muted">No extra notifiers yet (only your account email receives notifications).</p>
            )}
            <form
              className="flex max-w-md gap-2"
              onSubmit={(e: FormEvent) => wrap(async () => {
                const email = newNotifier.trim().toLowerCase();
                if (email && !notifiers.includes(email)) setNotifiers((prev) => [...prev, email]);
                setNewNotifier("");
              }, e)}
            >
              <Input type="email" aria-label="Notifier email" placeholder="ops@example.com" value={newNotifier} onChange={(e) => setNewNotifier(e.target.value)} />
              <Button type="submit" size="sm">Add email</Button>
            </form>
          </div>

          <Button
            size="sm"
            disabled={emailPrefs.loading}
            onClick={() => wrap(async () => {
              await api.put("/auth/email-notifications", { events: emailEvents, notifier_emails: notifiers });
              emailPrefs.refetch();
              setNotice("Email notification preferences saved.");
            })}
          >
            Save email preferences
          </Button>
        </CardContent>
      </Card>

      {hasPermission("users:manage") ? (
        <div className="mt-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2"><Users className="h-4 w-4 text-accent" /> User administration</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <form className="grid gap-2 md:grid-cols-4" onSubmit={(e: FormEvent) => wrap(async () => {
                await api.post("/auth/users", newUser);
                setNewUser({ email: "", display_name: "", password: "", role: "VIEWER" });
                users.refetch();
                setNotice("User created.");
              }, e)}>
                <Input placeholder="Email" aria-label="New user email" type="email" required value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
                <Input placeholder="Display name" aria-label="New user display name" required value={newUser.display_name} onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })} />
                <Input placeholder="Temporary password" aria-label="New user temporary password" type="password" required minLength={12} value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} />
                <div className="flex gap-1">
                  <Select aria-label="New user role" value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value as Role })}>
                    {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                  </Select>
                  <Button type="submit" size="sm">Add</Button>
                </div>
              </form>
              {users.loading ? <Skeleton className="h-32" /> : !users.data ? null : (
                <Table>
                  <TableHeader>
                    <TableRow><TableHead>Email</TableHead><TableHead>Role</TableHead><TableHead>Status</TableHead><TableHead>Actions</TableHead></TableRow>
                  </TableHeader>
                  <TableBody>
                    {users.data.map((u) => (
                      <TableRow key={u.id}>
                        <TableCell className="text-xs">{u.email}</TableCell>
                        <TableCell className="text-xs"><Badge variant="outline">{u.role}</Badge></TableCell>
                        <TableCell className="text-xs">{u.is_active ? "active" : "deactivated"}</TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            <Select
                              aria-label={`Role for ${u.email}`}
                              className="h-7 w-32 text-xs"
                              value={u.role}
                              disabled={busy}
                              onChange={async (e) => {
                                const nextRole = e.target.value as Role;
                                const ok = await confirm.confirm({
                                  title: `Change ${u.email}'s role to ${nextRole}?`,
                                  description: "Role changes take effect immediately and may revoke the user's existing sessions.",
                                  confirmLabel: "Change role",
                                  tone: "warning",
                                });
                                if (!ok) {
                                  // The select is controlled by server data; force a repaint to revert the option.
                                  forceRender((x) => x + 1);
                                  return;
                                }
                                await wrap(async () => {
                                  await api.patch(`/auth/users/${u.id}`, { role: nextRole });
                                  await users.refetch();
                                  toast.success("User role updated.");
                                });
                              }}
                            >
                              {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                            </Select>
                            <Button size="sm" variant="ghost" disabled={busy} onClick={() => void confirmed({
                              title: u.is_active ? `Deactivate ${u.email}?` : `Reactivate ${u.email}?`,
                              description: u.is_active
                                ? "The user will be signed out and unable to access the app until reactivated."
                                : "The user will be able to sign in again.",
                              confirmLabel: u.is_active ? "Deactivate user" : "Activate user",
                              tone: u.is_active ? "danger" : "primary",
                              success: u.is_active ? "User deactivated." : "User activated.",
                              run: async () => {
                                await api.patch(`/auth/users/${u.id}`, { is_active: !u.is_active });
                                await users.refetch();
                              },
                            })}>{u.is_active ? "Deactivate" : "Activate"}</Button>
                            <Button size="sm" variant="ghost" title="Issue one-time reset token" disabled={busy} onClick={() => void confirmed({
                              title: `Generate a reset token for ${u.email}?`,
                              description: "A one-time token will be generated and shown once. Share it through a trusted channel.",
                              confirmLabel: "Generate token",
                              tone: "warning",
                              success: "Reset token generated — copy it now.",
                              run: async () => {
                                const res = await api.post<{ reset_token: string }>(`/auth/users/${u.id}/reset-token`);
                                setOneTimeSecret(res.reset_token);
                              },
                            })}>Reset token</Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>
      ) : null}
    </Section>
  );
}
