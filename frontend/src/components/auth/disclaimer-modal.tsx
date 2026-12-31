import { Scale } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { BrandMark } from "@/components/layout/brand";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";

/**
 * Mandatory SEBI disclaimer gate. Rendered by ProtectedRoute instead of the
 * dashboard outlet while the current login session has not acknowledged, so
 * there is no dismiss/close path — only acknowledgement (or sign-out).
 */
export function DisclaimerModal() {
  const { acknowledgeDisclaimer, logout } = useAuth();
  const navigate = useNavigate();
  const [checked, setChecked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const checkboxRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    checkboxRef.current?.focus();
  }, []);

  const acknowledge = async () => {
    if (!checked || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await acknowledgeDisclaimer();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to record your acknowledgement. Please try again.");
      setSubmitting(false);
    }
  };

  const signOut = async () => {
    await logout();
    navigate("/login", { replace: true });
  };

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/75 p-3 backdrop-blur-sm sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-labelledby="disclaimer-title"
      onKeyDown={(event) => {
        if (event.key === "Escape") event.preventDefault();
      }}
    >
      <div className="flex max-h-[92vh] w-full max-w-2xl animate-fade-in flex-col overflow-hidden rounded-2xl border border-line bg-panel shadow-glow">
        <div className="flex items-center gap-3 border-b border-line px-5 py-4 sm:px-7 sm:py-5">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-accent">
            <Scale className="h-5 w-5" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2 id="disclaimer-title" className="text-base font-semibold tracking-tight text-ink sm:text-lg">
              Important Disclaimer
            </h2>
            <p className="text-xs leading-5 text-muted">
              Please read and acknowledge before continuing to MarketPulse AI.
            </p>
          </div>
          <div className="ml-auto hidden shrink-0 items-center gap-2 sm:flex">
            <BrandMark />
            <span className="text-sm font-semibold tracking-tight text-ink">
              MarketPulse <span className="text-accent">AI</span>
            </span>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-7 sm:py-5">
          <div className="rounded-xl border border-line/70 bg-bg/60 px-5 py-5 sm:px-6">
            <h3 className="text-[11px] font-bold uppercase tracking-[0.22em] text-ink">Disclaimer</h3>
            <div className="mt-3 space-y-4 text-sm leading-7 text-muted">
              <p>
                We are not registered with the Securities and Exchange Board of India (SEBI) as an Investment
                Adviser or Research Analyst. The information provided herein is for general informational and
                educational purposes only and does not constitute investment advice, research recommendations,
                or an offer or solicitation to buy, sell, or hold any securities or financial instruments.
              </p>
              <p>Please consult a SEBI-registered professional before making any investment decisions.</p>
            </div>
          </div>
        </div>

        <div className="border-t border-line px-5 py-4 sm:px-7 sm:py-5">
          {error ? (
            <p role="alert" className="mb-3 rounded-lg border border-bear/30 bg-bear/10 px-3 py-2 text-xs leading-5 text-bear">
              {error}
            </p>
          ) : null}
          <label htmlFor="disclaimer-acknowledge" className="flex cursor-pointer items-start gap-3 text-sm leading-6 text-ink">
            <input
              ref={checkboxRef}
              id="disclaimer-acknowledge"
              type="checkbox"
              checked={checked}
              onChange={(event) => setChecked(event.target.checked)}
              disabled={submitting}
              className="focus-ring mt-1 h-5 w-5 shrink-0 cursor-pointer rounded border-line bg-panel2 accent-[#4f8cff] disabled:cursor-not-allowed disabled:opacity-50"
            />
            <span>I have read and understand the disclaimer above.</span>
          </label>
          <div className="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-between">
            <Button variant="ghost" size="sm" onClick={signOut} disabled={submitting} className="self-center sm:self-auto">
              Sign out instead
            </Button>
            <Button onClick={acknowledge} disabled={!checked || submitting} className="h-10 px-5 sm:w-auto" autoFocus={false}>
              {submitting ? "Recording…" : "I Acknowledge & Continue"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
