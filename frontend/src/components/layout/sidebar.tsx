import { LogOut, X } from "lucide-react";
import { useEffect } from "react";
import { NavLink, useNavigate } from "react-router-dom";
import { BrandMark } from "@/components/layout/brand";
import { NAV_GROUPS } from "@/components/layout/nav";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";

export function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { user, hasPermission, logout } = useAuth();

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);
  const navigate = useNavigate();
  return (
    <>
      {open ? (
        <div className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm lg:hidden" onClick={onClose} aria-hidden />
      ) : null}
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-50 flex w-60 flex-col border-r border-line bg-panel/95 backdrop-blur transition-transform duration-200 lg:translate-x-0",
          open ? "translate-x-0" : "-translate-x-full",
        )}
        aria-label="Primary navigation"
      >
        <div className="flex h-14 items-center justify-between border-b border-line px-4">
          <div className="flex items-center gap-2.5">
            <BrandMark />
            <div className="leading-tight">
              <p className="text-sm font-semibold tracking-tight">
                MarketPulse <span className="text-accent">AI</span>
              </p>
              <p className="text-[9px] uppercase tracking-[0.18em] text-muted">intelligence terminal</p>
            </div>
          </div>
          <Button variant="ghost" size="icon" className="h-11 w-11 lg:hidden" onClick={onClose} aria-label="Close menu">
            <X className="h-4 w-4" />
          </Button>
        </div>

        <nav className="flex-1 space-y-5 overflow-y-auto px-2.5 py-4">
          {NAV_GROUPS.map((group) => {
            const visible = group.items.filter((item) => !item.permission || hasPermission(item.permission));
            if (visible.length === 0) return null;
            return (
            <div key={group.label}>
              <p className="mb-1.5 px-2 text-[9px] font-semibold uppercase tracking-[0.16em] text-muted">
                {group.label}
              </p>
              <ul className="space-y-0.5">
                {visible.map((item) => (
                  <li key={item.to}>
                    <NavLink
                      to={item.to}
                      end={item.end}
                      onClick={onClose}
                      className={({ isActive }) =>
                        cn(
                          "focus-ring flex min-h-11 items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors",
                          isActive
                            ? "bg-accent/10 text-accent shadow-[inset_2px_0_0_0_#4f8cff]"
                            : "text-muted hover:bg-white/[0.03] hover:text-ink",
                        )
                      }
                    >
                      <item.icon className="h-4 w-4 shrink-0" />
                      {item.label}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
            );
          })}
        </nav>

        <div className="space-y-2 border-t border-line px-4 py-3 text-[10px] leading-4 text-muted/70">
          {user ? (
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate font-medium text-ink">{user.display_name || user.email}</p>
                <Badge variant="outline" className="mt-0.5">{user.role}</Badge>
              </div>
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
                <LogOut className="h-3.5 w-3.5" />
              </Button>
            </div>
          ) : null}
          <p className="font-medium text-muted">Research terminal · v0.1</p>
          <p>No automated trading. Predictions are uncalibrated unless verified.</p>
        </div>
      </aside>
    </>
  );
}
