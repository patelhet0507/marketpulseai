import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertOctagon, Home, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";

interface Props {
  children: ReactNode;
  /** Optional label for the boundary (shown in the diagnostic reference). */
  scope?: string;
}

interface State {
  error: Error | null;
  reference: string;
}

interface StoredError {
  reference: string;
  timestamp: string;
  scope: string;
  route: string;
  message: string;
  componentStack: string | undefined;
  errorName: string;
}

const STORAGE_KEY = "mp_error_boundary_logs";
const MAX_STORED_ERRORS = 50;

function makeReference(scope?: string): string {
  const rand = Math.random().toString(36).slice(2, 8).toUpperCase();
  return `UI-${(scope ?? "APP").toUpperCase().slice(0, 12)}-${Date.now().toString(36).toUpperCase()}-${rand}`;
}

function sanitizeErrorMessage(message: string | null | undefined): string {
  return (message ?? "")
    .replace(/sk-[a-zA-Z0-9]{20,}/g, "sk-[REDACTED]")
    .replace(/Bearer\s+[A-Za-z0-9\-._+/]+/g, "Bearer [REDACTED]")
    .replace(/password[=:]\s*\S+/gi, "password=[REDACTED]")
    .replace(/api[_-]?key[=:]\s*\S+/gi, "api_key=[REDACTED]")
    .replace(/totp[=:]\s*\S+/gi, "totp=[REDACTED]")
    .replace(/refresh[_-]?token[=:]\s*\S+/gi, "refresh_token=[REDACTED]")
    .replace(/SECRET_[A-Z0-9_]+/gi, "[REDACTED]")
    .replace(/[a-zA-Z0-9]{40,}/g, "[REDACTED]");
}

function sanitizeStackTrace(stack: string | undefined): string | undefined {
  if (!stack) return stack;
  return stack.split("\n").map(line => sanitizeErrorMessage(line)).join("\n");
}

function getStoredErrors(): StoredError[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    return JSON.parse(raw) as StoredError[];
  } catch {
    return [];
  }
}

function storeError(error: StoredError): void {
  try {
    const existing = getStoredErrors();
    const updated = [error, ...existing].slice(0, MAX_STORED_ERRORS);
    localStorage.setItem(STORAGE_KEY, JSON.stringify(updated));
  } catch {
    /* localStorage unavailable or quota exceeded */
  }
}

/**
 * Look up a previously-stored error by its diagnostic reference.
 * Returns null if no matching error is found (e.g. localStorage cleared).
 */
export function getErrorByReference(reference: string): StoredError | null {
  const errors = getStoredErrors();
  return errors.find(e => e.reference === reference) ?? null;
}

/**
 * Top-level / route-level crash boundary. Shows a professional fallback
 * instead of a blank screen. Never renders raw stack traces to users; the
 * diagnostic reference is safe to share with support.
 *
 * Errors are persisted to localStorage so they survive page refreshes and
 * can be looked up via getErrorByReference(). Sensitive values (API keys,
 * tokens, passwords) are redacted before storage.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, reference: "" };

  private readonly scope: string;

  constructor(props: Props) {
    super(props);
    this.scope = props.scope ?? "app";
  }

  static getDerivedStateFromError(error: Error): State {
    return { error, reference: "" };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    const reference = makeReference(this.scope);
    this.setState({ reference });

    const route = typeof window !== "undefined" ? window.location.pathname : "unknown";

    const storedError: StoredError = {
      reference,
      timestamp: new Date().toISOString(),
      scope: this.scope,
      route,
      message: sanitizeErrorMessage(error.message ?? ""),
      componentStack: sanitizeStackTrace(info.componentStack as string),
      errorName: error.name,
    };

    storeError(storedError);

    // Keep the full detail in the console for developers; the UI only shows
    // the safe reference. No secrets are expected in render errors.
    // eslint-disable-next-line no-console
    console.error("[ErrorBoundary]", this.scope, error, info.componentStack);
  }

  handleReset = () => {
    this.setState({ error: null, reference: "" });
  };

  handleHome = () => {
    this.setState({ error: null, reference: "" });
    window.location.assign("/");
  };

  render() {
    const { error, reference } = this.state;
    if (!error) return this.props.children;

    return (
      <div className="flex min-h-[70vh] items-center justify-center px-4 py-10">
        <div className="panel w-full max-w-lg p-7 text-center sm:p-10">
          <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-bear/30 bg-bear/10">
            <AlertOctagon className="h-7 w-7 text-bear" aria-hidden />
          </div>
          <h1 className="mt-5 text-xl font-semibold text-ink">This section hit an unexpected problem</h1>
          <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-muted">
            Your data and saved selections are safe. You can try again, return to the dashboard, or reload the page.
            If the problem continues, share the diagnostic reference below.
          </p>
          <p className="mt-4 inline-block rounded-lg border border-line bg-bg/60 px-3 py-1.5 font-mono text-[11px] tracking-wide text-muted">
            Reference: {reference}
          </p>
          <div className="mt-6 flex flex-col justify-center gap-2.5 sm:flex-row">
            <Button onClick={this.handleReset} className="gap-2">
              <RotateCcw className="h-4 w-4" /> Try again
            </Button>
            <Button variant="secondary" onClick={this.handleHome} className="gap-2">
              <Home className="h-4 w-4" /> Return to dashboard
            </Button>
          </div>
        </div>
      </div>
    );
  }
}

/**
 * Route-level wrapper with its own reset key (e.g. location pathname).
 */
export function RouteErrorBoundary({ children, resetKey }: { children: ReactNode; resetKey?: string }) {
  return (
    <ErrorBoundary key={resetKey} scope="route">
      {children}
    </ErrorBoundary>
  );
}
