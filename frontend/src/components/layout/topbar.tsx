import { Bell, KeyRound, LogOut, Menu, Search } from "lucide-react";
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ALL_NAV_ITEMS } from "@/components/layout/nav";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { useApi } from "@/hooks/useApi";
import { api, getStoredApiKey } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { HealthStatus } from "@/lib/types";

interface PublicSettings {
  app_name: string;
  environment: string;
  demo_mode: boolean;
  auth_required: boolean;
  push_server_enabled: boolean;
}

export function Topbar({ onMenu }: { onMenu: () => void }) {
  const [query, setQuery] = useState("");
  const navigate = useNavigate();
  const location = useLocation();
  const current = [...ALL_NAV_ITEMS]
    .sort((a, b) => b.to.length - a.to.length)
    .find((item) => (item.end ? location.pathname === item.to : location.pathname.startsWith(item.to)));
  const { user, logout } = useAuth();
  const hasKey = Boolean(getStoredApiKey());
  const { data: health } = useApi(() => api.get<HealthStatus>("/health"), []);
  const { data: publicSettings } = useApi(() => api.get<PublicSettings>("/settings/public"), []);

  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-bg/80 px-4 backdrop-blur-md sm:px-6">
      <Button variant="ghost" size="icon" className="h-11 w-11 lg:hidden" onClick={onMenu} aria-label="Open menu">
        <Menu className="h-4 w-4" />
      </Button>

      <div className="hidden min-w-0 items-center gap-2 text-xs text-muted sm:flex">
        <span className="text-muted/60">MarketPulse</span>
        <span className="text-muted/40">/</span>
        <span className="truncate font-medium text-ink">{current?.label ?? "Terminal"}</span>
      </div>

      <form
        className="relative ml-auto hidden w-full max-w-xs md:block"
        onSubmit={(event) => {
          event.preventDefault();
          navigate(`/feed?q=${encodeURIComponent(query)}`);
        }}
        role="search"
      >
        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search intelligence…"
          className="focus-ring h-8 w-full rounded-lg border border-line bg-panel2 pl-8 pr-3 text-xs text-ink placeholder:text-muted/60"
          aria-label="Search intelligence feed"
        />
      </form>

      <div className="ml-auto flex items-center gap-1.5 md:ml-0">
        {health ? (
          <Badge variant={health.status === "ok" ? "live" : "bear"} title={`DB: ${health.database}`}>
            <span className="h-1 w-1 rounded-full bg-current" /> API {health.status}
          </Badge>
        ) : (
          <Badge variant="outline">API offline</Badge>
        )}
        {publicSettings?.demo_mode ? <Badge variant="demo">demo mode</Badge> : null}
        {user ? <Badge variant="outline">{user.role}</Badge> : null}
        <Link
          to="/settings"
          title={user ? "Account & security" : hasKey ? "API key configured" : "No API key configured"}
          aria-label={user ? "Account and security settings" : "API key settings"}
          className={buttonVariants({ variant: "ghost", size: "icon" })}
        >
          <KeyRound className={user || hasKey ? "h-4 w-4 text-bull" : "h-4 w-4 text-muted"} />
        </Link>
        {user ? (
          <Button
            variant="ghost"
            size="icon"
            aria-label="Sign out"
            title="Sign out"
            onClick={async () => {
              await logout();
              navigate("/login", { replace: true });
            }}
          >
            <LogOut className="h-4 w-4" />
          </Button>
        ) : null}
        <Link
          to="/notifications"
          aria-label="Notifications"
          className={buttonVariants({ variant: "ghost", size: "icon" })}
        >
          <Bell className="h-4 w-4" />
        </Link>
      </div>
    </header>
  );
}
