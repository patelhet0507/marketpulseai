import { AlertTriangle, Lock, LogIn } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { BrandMark } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label } from "@/components/ui/input";
import { useAuth } from "@/lib/auth";
import { ApiError } from "@/lib/api";

export default function LoginPage() {
  const { config, user, loading, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const from = (location.state as { from?: string } | null)?.from ?? "/";
  const sessionExpiredNotice = Boolean((location.state as { expired?: boolean } | null)?.expired);
  if (!loading && user) return <Navigate to={from} replace />;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(email, password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to sign in");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-bg px-4 py-12">
      <div className="w-full max-w-md space-y-6">
        <div className="flex items-center justify-center gap-3">
          <BrandMark />
          <div>
            <p className="text-lg font-semibold tracking-tight">MarketPulse <span className="text-accent">AI</span></p>
            <p className="text-[10px] uppercase tracking-[0.18em] text-muted">secure intelligence terminal</p>
          </div>
        </div>
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Lock className="h-4 w-4 text-accent" /> Sign in</CardTitle>
          </CardHeader>
          <CardContent>
            <form className="space-y-4" onSubmit={submit}>
              {sessionExpiredNotice && !error ? (
                <div role="alert" className="flex items-start gap-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2.5 text-xs leading-5 text-warn">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>Your session expired for security. Please sign in again to continue where you left off.</span>
                </div>
              ) : null}
              {error ? <ErrorState message={error} /> : null}
              <div>
                <Label htmlFor="login-email">Email</Label>
                <Input
                  id="login-email"
                  type="email"
                  autoComplete="username"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                />
              </div>
              <div>
                <Label htmlFor="login-password">Password</Label>
                <Input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
              <Button type="submit" className="w-full" disabled={submitting}>
                <LogIn className="h-4 w-4" /> {submitting ? "Signing in…" : "Sign in"}
              </Button>
              {config?.registration_enabled ? (
                <p className="text-center text-xs text-muted">
                  Need an account? <Link to="/register" className="text-accent hover:underline">Create one</Link>
                </p>
              ) : null}
              {config?.password_reset_enabled ? (
                <p className="text-center text-xs text-muted">
                  <Link to="/forgot-password" className="text-accent hover:underline">Forgot your password?</Link>
                </p>
              ) : null}
              {!config?.auth_required ? (
                <p className="text-center text-[11px] text-muted">
                  Authentication is not required in this local development instance.{" "}
                  <Link to="/" className="text-accent hover:underline">Continue to dashboard</Link>
                </p>
              ) : null}
            </form>
          </CardContent>
        </Card>
        <p className="text-center text-[10px] text-muted/70">
          Research-only platform. No automated trading or investment advice.
        </p>
      </div>
    </div>
  );
}
