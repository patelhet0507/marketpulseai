// Centralized, safe error translation for the whole application.
//
// Rules:
// - Never surface raw stack traces, SQL, file paths or secrets.
// - Preserve a safe technical reference (request/correlation id + status).
// - Prefer the backend's own human message when it is safe and specific.
// - Provide operation-aware fallbacks for the main product areas.

import { ApiError } from "@/lib/api";

export type ErrorArea =
  | "general"
  | "auth"
  | "angelone"
  | "signals"
  | "scalper"
  | "watchlist"
  | "telegram"
  | "settings"
  | "marketdata";

export interface ErrorDescription {
  /** Stable machine-readable code, e.g. ANGELONE_RATE_LIMITED. */
  code: string;
  title: string;
  /** User-facing, plain-language explanation. */
  message: string;
  /** Safe technical reference for support/debugging. */
  reference?: string;
  status?: number;
  retryable: boolean;
}

interface AreaHints {
  unavailable: string;
  failed: string;
}

const AREA_HINTS: Record<ErrorArea, AreaHints> = {
  general: {
    unavailable: "The service is temporarily unavailable. Please try again in a moment.",
    failed: "Something went wrong while processing your request.",
  },
  auth: {
    unavailable: "The authentication service is temporarily unavailable. Please try again.",
    failed: "We could not complete the authentication request.",
  },
  angelone: {
    unavailable: "Angel One market data is temporarily unavailable. The backend may be reconnecting.",
    failed: "Unable to complete the Angel One request.",
  },
  signals: {
    unavailable: "Market signals are temporarily unavailable. Live data may be refreshing.",
    failed: "Unable to calculate market signals right now.",
  },
  scalper: {
    unavailable: "Scalper screener data is temporarily unavailable.",
    failed: "Unable to load the screener results.",
  },
  watchlist: {
    unavailable: "Watchlist data is temporarily unavailable.",
    failed: "We could not save your watchlist change.",
  },
  telegram: {
    unavailable: "Telegram integration is temporarily unavailable.",
    failed: "Telegram notification settings could not be updated.",
  },
  settings: {
    unavailable: "Settings service is temporarily unavailable.",
    failed: "Your settings could not be saved.",
  },
  marketdata: {
    unavailable: "Market data is temporarily unavailable.",
    failed: "Unable to fetch the latest market data.",
  },
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : null;
}

function extractReference(error: ApiError): string | undefined {
  const ctx = asRecord(error.context);
  const candidates = [
    ctx?.request_id,
    ctx?.correlation_id,
    ctx?.requestId,
    ctx?.correlationId,
    asRecord(ctx?.error)?.request_id,
  ];
  const found = candidates.find((v): v is string => typeof v === "string" && v.length > 0);
  if (found) return found;
  return error.status ? `HTTP ${error.status}` : undefined;
}

/** Detect sensitive leakage in a backend message before showing it verbatim. */
function isUnsafeMessage(message: string): boolean {
  return /traceback|sqlalchemy|psycopg|sqlite3\.|file "|c:\\|d:\\|\/home\/|\/app\/|api[_-]?key\s*=|password\s*=|totp|secret|bearer\s+[a-z0-9._-]{12,}/i.test(
    message,
  );
}

function safeBackendDetail(error: ApiError): string | null {
  const detail = (error.detail ?? "").trim();
  if (!detail || isUnsafeMessage(detail)) return null;
  // FastAPI validation arrays are flattened by the API layer; keep them but cap length.
  return detail.length > 400 ? `${detail.slice(0, 397)}…` : detail;
}

function codeFor(status: number, area: ErrorArea, detail: string): { code: string; title: string; retryable: boolean } {
  const d = detail.toLowerCase();
  if (status === 0) {
    return { code: "NETWORK_UNAVAILABLE", title: "Connection problem", retryable: true };
  }
  if (status === 401) {
    if (d.includes("expired") || d.includes("session")) {
      return { code: "AUTH_SESSION_EXPIRED", title: "Session expired", retryable: false };
    }
    return { code: "AUTH_REQUIRED", title: "Sign in required", retryable: false };
  }
  if (status === 403) return { code: "FORBIDDEN", title: "Permission denied", retryable: false };
  if (status === 404) {
    if (area === "angelone" || d.includes("instrument") || d.includes("symbol")) {
      return { code: "INSTRUMENT_NOT_FOUND", title: "Instrument unavailable", retryable: false };
    }
    return { code: "NOT_FOUND", title: "Not found", retryable: false };
  }
  if (status === 409) return { code: "CONFLICT", title: "Already exists", retryable: false };
  if (status === 422 || status === 400) {
    return { code: "VALIDATION_ERROR", title: "Check the highlighted fields", retryable: false };
  }
  if (status === 429 || d.includes("rate limit")) {
    if (area === "angelone" || d.includes("angel")) {
      return { code: "ANGELONE_RATE_LIMITED", title: "Angel One rate limit reached", retryable: true };
    }
    return { code: "RATE_LIMITED", title: "Too many requests", retryable: true };
  }
  if (status === 503 || status === 502 || status === 504) {
    if (area === "angelone" || d.includes("angel one") || d.includes("angelone")) {
      if (d.includes("auth") || d.includes("login") || d.includes("credential")) {
        return { code: "ANGELONE_AUTH_FAILED", title: "Angel One authentication failed", retryable: false };
      }
      return { code: "ANGELONE_UNAVAILABLE", title: "Angel One unavailable", retryable: true };
    }
    return { code: "UPSTREAM_UNAVAILABLE", title: "Service temporarily unavailable", retryable: true };
  }
  if (status >= 500) return { code: "INTERNAL_ERROR", title: "Something went wrong", retryable: true };
  return { code: "REQUEST_FAILED", title: "Request failed", retryable: false };
}

export interface DescribeOptions {
  area?: ErrorArea;
  /** What the user was trying to do, e.g. "save watchlist". */
  action?: string;
  /** Override the fallback message entirely (still uses backend detail when safe). */
  fallback?: string;
}

/** Convert any thrown value into a consistent, safe error description. */
export function describeError(error: unknown, options: DescribeOptions = {}): ErrorDescription {
  const area = options.area ?? "general";
  const hints = AREA_HINTS[area];

  if (error instanceof ApiError) {
    const detail = safeBackendDetail(error);
    const meta = codeFor(error.status, area, error.detail ?? "");
    let message: string;

    if (error.status === 0) {
      message =
        options.fallback ??
        "We could not reach the server. Check your connection — the backend may be waking up on the free tier.";
    } else if (meta.code === "AUTH_SESSION_EXPIRED") {
      message = "Your session has expired. Please sign in again to continue.";
    } else if (meta.code === "AUTH_REQUIRED") {
      message = "Please sign in to continue.";
    } else if (meta.code === "FORBIDDEN") {
      message = "Your account does not have permission to perform this action.";
    } else if (meta.code === "ANGELONE_RATE_LIMITED") {
      message = "Angel One is throttling requests. Please wait a few seconds and try again.";
    } else if (meta.code === "ANGELONE_AUTH_FAILED") {
      message = "Angel One authentication failed. Check the backend Angel One credentials and session.";
    } else if (meta.code === "ANGELONE_UNAVAILABLE") {
      message = detail ?? hints.unavailable;
    } else if (meta.code === "INSTRUMENT_NOT_FOUND") {
      message = detail ?? "The selected exchange does not have this instrument available.";
    } else if (meta.code === "VALIDATION_ERROR") {
      message = detail ?? "Some values were invalid. Review the form and try again.";
    } else if (meta.code === "CONFLICT") {
      message = detail ?? "An item with the same name already exists.";
    } else if (error.status >= 500) {
      // Never echo raw 500 bodies; show a generic message + reference.
      message = options.fallback ?? hints.failed;
    } else {
      message = detail ?? options.fallback ?? hints.failed;
    }

    return {
      code: meta.code,
      title: meta.title,
      message,
      reference: extractReference(error),
      status: error.status || undefined,
      retryable: meta.retryable,
    };
  }

  if (error instanceof Error) {
    // Network-layer TypeError messages are safe and useful.
    const raw = error.message || "";
    if (/failed to fetch|networkerror|load failed/i.test(raw)) {
      return {
        code: "NETWORK_UNAVAILABLE",
        title: "Connection problem",
        message:
          options.fallback ??
          "We could not reach the server. Check your connection — the backend may be waking up.",
        retryable: true,
      };
    }
    if (/timeout|timed out|aborted/i.test(raw)) {
      return {
        code: "REQUEST_TIMEOUT",
        title: "Request timed out",
        message: options.fallback ?? "The request took too long. Please try again.",
        retryable: true,
      };
    }
    return {
      code: "UNEXPECTED_ERROR",
      title: "Unexpected error",
      message: options.fallback ?? hints.failed,
      reference: raw.length <= 120 && !isUnsafeMessage(raw) ? raw : undefined,
      retryable: true,
    };
  }

  return {
    code: "UNKNOWN_ERROR",
    title: "Unexpected error",
    message: options.fallback ?? hints.failed,
    retryable: true,
  };
}
