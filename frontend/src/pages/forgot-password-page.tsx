import { KeyRound, Mail } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, Navigate } from "react-router-dom";
import { BrandMark } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Label } from "@/components/ui/input";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export default function ForgotPasswordPage() {
  const { config, loading } = useAuth();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  if (!loading && config && !config.password_reset_enabled) {
    return <Navigate to="/login" replace />;
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await api.post("/auth/password-reset/request", { email });
      setSent(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to request a reset");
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
            <CardTitle className="flex items-center gap-2"><KeyRound className="h-4 w-4 text-accent" /> Reset password</CardTitle>
          </CardHeader>
          <CardContent>
            {sent ? (
              <div className="space-y-4">
                <p className="rounded-lg border border-bull/30 bg-bull/10 px-3 py-2 text-xs text-bull">
                  If an account exists for that email, a one-time reset token has been issued and emailed to you.
                  It expires in 30 minutes.
                </p>
                <p className="text-center text-xs text-muted">
                  <Link to="/login" className="text-accent hover:underline">Back to sign in</Link>
                </p>
              </div>
            ) : (
              <form className="space-y-4" onSubmit={submit}>
                {error ? <ErrorState message={error} /> : null}
                <p className="text-xs text-muted">
                  Enter your account email and we will send a one-time reset token.
                </p>
                <div>
                  <Label htmlFor="forgot-email" className="flex items-center gap-1.5"><Mail className="h-3.5 w-3.5" /> Email</Label>
                  <Input
                    id="forgot-email"
                    type="email"
                    autoComplete="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                  />
                </div>
                <Button type="submit" className="w-full" disabled={submitting}>
                  {submitting ? "Sending…" : "Email reset token"}
                </Button>
                <p className="text-center text-xs text-muted">
                  Remembered it? <Link to="/login" className="text-accent hover:underline">Sign in</Link>
                </p>
              </form>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
