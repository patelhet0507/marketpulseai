import { KeyRound, ShieldCheck, UserPlus, Users } from "lucide-react";
import { useState, type FormEvent } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Section } from "@/components/common/section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/useApi";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Role, UserProfile } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

const ROLES: Role[] = ["SUPERADMIN", "OWNER", "ADMIN", "RESEARCHER", "VIEWER"];

export default function AdminPage() {
  const { user: currentUser, role } = useAuth();
  const { data: users, loading, error, refetch } = useApi(() => api.get<UserProfile[]>("/auth/users"), []);
  const { data: telegramOverview } = useApi(
    () =>
      api.get<{
        bot_configured: boolean;
        bot_reachable: boolean;
        bot_username?: string | null;
        group_configured: boolean;
        verified_users: number;
        group_members: number;
        pending_deliveries: number;
        failed_deliveries: number;
        last_successful_notification_at?: string | null;
        last_notification_failure_at?: string | null;
      }>("/telegram/admin/overview"),
    [],
  );
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [oneTimeSecret, setOneTimeSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [newUser, setNewUser] = useState({ email: "", display_name: "", password: "", role: "VIEWER" as Role });

  const wrap = async (action: () => Promise<void>, event?: FormEvent) => {
    event?.preventDefault();
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await action();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : String(err));
    } finally {
      setBusy(false);
    }
  };

  const createUser = (event: FormEvent) =>
    wrap(async () => {
      await api.post("/auth/users", newUser);
      setNewUser({ email: "", display_name: "", password: "", role: "VIEWER" });
      setNotice("User created.");
      refetch();
    }, event);

  const changeRole = (target: UserProfile, next: Role) =>
    wrap(async () => {
      await api.patch(`/auth/users/${target.id}`, { role: next });
      setNotice(`Role updated for ${target.email}.`);
      refetch();
    });

  const toggleActive = (target: UserProfile) =>
    wrap(async () => {
      await api.patch(`/auth/users/${target.id}`, { is_active: !target.is_active });
      setNotice(target.is_active ? `${target.email} deactivated.` : `${target.email} activated.`);
      refetch();
    });

  const issueResetToken = (target: UserProfile) =>
    wrap(async () => {
      const res = await api.post<{ reset_token: string }>(`/auth/users/${target.id}/reset-token`);
      setOneTimeSecret(res.reset_token);
    });

  const activeCount = users?.filter((u) => u.is_active).length ?? 0;
  const adminCount = users?.filter((u) => u.role === "OWNER" || u.role === "ADMIN").length ?? 0;

  return (
    <div className="animate-fade-in space-y-4">
      <PageHeader
        eyebrow="Administration"
        title="Admin Dashboard"
        description={`Owner-level administration${role ? ` — signed in as ${role}` : ""}. Only OWNER/ADMIN accounts can open this page; the backend enforces every action.`}
      />

      {actionError ? <ErrorState message={actionError} /> : null}
      {notice ? (
        <p className="rounded-lg border border-bull/30 bg-bull/10 px-3 py-2 text-xs text-bull">{notice}</p>
      ) : null}
      {oneTimeSecret ? (
        <div className="rounded-lg border border-accent/40 bg-accent/10 px-3 py-2 text-xs">
          <p className="font-medium text-ink">Password reset token — copy it now; it will not be shown again</p>
          <code className="mono mt-1 block break-all text-ink">{oneTimeSecret}</code>
          <Button size="sm" variant="ghost" className="mt-1" onClick={() => setOneTimeSecret(null)}>Dismiss</Button>
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-3">
        <Card>
          <CardContent className="flex items-center gap-3 py-4">
            <Users className="h-5 w-5 text-accent" />
            <div>
              <p className="text-lg font-semibold">{users?.length ?? "—"}</p>
              <p className="text-[11px] text-muted">total accounts</p>
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="flex items-center gap-3 py-4">
            <ShieldCheck className="h-5 w-5 text-accent" />
            <div>
              <p className="text-lg font-semibold">{activeCount}</p>
              <p className="text-[11px] text-muted">active accounts</p>
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="flex items-center gap-3 py-4">
            <KeyRound className="h-5 w-5 text-accent" />
            <div>
              <p className="text-lg font-semibold">{adminCount}</p>
              <p className="text-[11px] text-muted">owners + admins</p>
            </div>
          </CardContent>
        </Card>
      </div>

      <Section title="Central Telegram group" description="One platform bot + one private group for verified users. No secrets are shown here.">
        {telegramOverview ? (
          <div className="grid gap-2 px-4 py-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
            {[
              ["Bot configured", telegramOverview.bot_configured ? "yes" : "no"],
              ["Bot reachable", telegramOverview.bot_reachable ? "yes" : "no"],
              ["Bot username", telegramOverview.bot_username ? `@${telegramOverview.bot_username}` : "not set"],
              ["Group configured", telegramOverview.group_configured ? "yes" : "no"],
              ["Verified users", String(telegramOverview.verified_users)],
              ["Group members", String(telegramOverview.group_members)],
              ["Pending deliveries", String(telegramOverview.pending_deliveries)],
              ["Failed deliveries", String(telegramOverview.failed_deliveries)],
              ["Last successful notification", telegramOverview.last_successful_notification_at ? formatDateTime(telegramOverview.last_successful_notification_at) : "never"],
              ["Last notification failure", telegramOverview.last_notification_failure_at ? formatDateTime(telegramOverview.last_notification_failure_at) : "never"],
            ].map(([label, value]) => (
              <div key={label} className="flex items-center justify-between border-b border-line/40 pb-1.5">
                <span className="text-muted">{label}</span>
                <span className="mono">{value}</span>
              </div>
            ))}
          </div>
        ) : (
          <p className="px-4 py-3 text-xs text-muted">Telegram overview unavailable (admins only).</p>
        )}
      </Section>

      <Section title="Add a user" description="Create an account with any role. The user signs in with the temporary password you set — share it out-of-band and ask them to change it.">
        <form className="grid gap-2 px-4 py-3 md:grid-cols-5" onSubmit={createUser}>
          <div>
            <Label htmlFor="admin-new-email">Email</Label>
            <Input id="admin-new-email" type="email" required value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
          </div>
          <div>
            <Label htmlFor="admin-new-name">Display name</Label>
            <Input id="admin-new-name" required value={newUser.display_name} onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })} />
          </div>
          <div>
            <Label htmlFor="admin-new-password">Temporary password</Label>
            <Input id="admin-new-password" type="password" required minLength={12} autoComplete="new-password" value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} />
          </div>
          <div>
            <Label htmlFor="admin-new-role">Role</Label>
            <Select id="admin-new-role" value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value as Role })}>
              {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
            </Select>
          </div>
          <div className="flex items-end">
            <Button type="submit" size="sm" disabled={busy} className="w-full md:w-auto">
              <UserPlus className="h-3.5 w-3.5" /> Add user
            </Button>
          </div>
        </form>
      </Section>

      <Section title="All accounts" description="Roles and activation take effect immediately; role or activation changes revoke the account's sessions.">
        {loading ? (
          <Skeleton className="h-40 w-full" />
        ) : error ? (
          <ErrorState message={error} onRetry={refetch} />
        ) : !users?.length ? (
          <EmptyState title="No accounts yet" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Email</TableHead>
                <TableHead>Display name</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Created</TableHead>
                <TableHead>Last login</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {users.map((target) => {
                const isSelf = target.id === currentUser?.id;
                return (
                  <TableRow key={target.id}>
                    <TableCell className="mono">
                      {target.email}{isSelf ? " (you)" : ""}
                      {target.is_platform_owner ? <Badge variant="live" className="ml-2">platform owner</Badge> : null}
                    </TableCell>
                    <TableCell>{target.display_name ?? "—"}</TableCell>
                    <TableCell>
                      <Select
                        aria-label={`Role for ${target.email}`}
                        value={target.role}
                        disabled={busy || isSelf}
                        title={isSelf ? "You cannot change your own role" : undefined}
                        onChange={(e) => void changeRole(target, e.target.value as Role)}
                      >
                        {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                      </Select>
                    </TableCell>
                    <TableCell>
                      <Badge variant={target.is_active ? "bull" : "demo"}>{target.is_active ? "active" : "inactive"}</Badge>
                    </TableCell>
                    <TableCell>{formatDateTime(target.created_at)}</TableCell>
                    <TableCell>{target.last_login_at ? formatDateTime(target.last_login_at) : "never"}</TableCell>
                    <TableCell>
                      <div className="flex justify-end gap-1.5">
                        <Button size="sm" variant="secondary" disabled={busy} title="Issue a one-time password reset token (shown once)" onClick={() => void issueResetToken(target)}>
                          Reset token
                        </Button>
                        <Button
                          size="sm"
                          variant={target.is_active ? "danger" : "secondary"}
                          disabled={busy || isSelf}
                          title={isSelf ? "You cannot deactivate your own account" : undefined}
                          onClick={() => void toggleActive(target)}
                        >
                          {target.is_active ? "Deactivate" : "Activate"}
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
