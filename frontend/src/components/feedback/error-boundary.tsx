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

function makeReference(scope?: string): string {
  const rand = Math.random().toString(36).slice(2, 8).toUpperCase();
  return `UI-${(scope ?? "APP").toUpperCase().slice(0, 12)}-${Date.now().toString(36).toUpperCase()}-${rand}`;
}

/**
 * Top-level / route-level crash boundary. Shows a professional fallback
 * instead of a blank screen. Never renders raw stack traces to users; the
 * diagnostic reference is safe to share with support.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, reference: "" };

  static getDerivedStateFromError(error: Error): State {
    return { error, reference: makeReference() };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Keep the full detail in the console for developers; the UI only shows
    // the safe reference. No secrets are expected in render errors.
    // eslint-disable-next-line no-console
    console.error("[ErrorBoundary]", this.props.scope ?? "app", error, info.componentStack);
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

/** Route-level wrapper with its own reset key (e.g. location pathname). */
export function RouteErrorBoundary({ children, resetKey }: { children: ReactNode; resetKey?: string }) {
  return (
    <ErrorBoundary key={resetKey} scope="route">
      {children}
    </ErrorBoundary>
  );
}
