// Production fallback: if a deployment (e.g. a Vercel preview) was built
// without VITE_API_BASE_URL, or with a localhost value baked in, talking to
// localhost:8000 always fails for real users. Fall back to the deployed
// backend instead; in dev (vite) keep the familiar localhost default.
const PRODUCTION_API_URL = "https://marketpulseai-2jv4.onrender.com/api";
const envUrl = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim();
const BASE_URL: string =
  envUrl && !(import.meta.env.PROD && /localhost|127\.0\.0\.1/.test(envUrl))
    ? envUrl
    : import.meta.env.PROD
      ? PRODUCTION_API_URL
      : "http://localhost:8000/api";

// Legacy single-user API key (explicitly entered by the user; never a session token).
// New accounts authenticate via HttpOnly cookies / in-memory short-lived access tokens.
const API_KEY_STORAGE = "marketpulse.apiKey";
const CSRF_COOKIE = "mp_csrf";

export function getStoredApiKey(): string {
  try {
    return localStorage.getItem(API_KEY_STORAGE) ?? "";
  } catch {
    return "";
  }
}

export function setStoredApiKey(key: string): void {
  try {
    if (key) localStorage.setItem(API_KEY_STORAGE, key);
    else localStorage.removeItem(API_KEY_STORAGE);
  } catch {
    /* storage unavailable */
  }
}

export function getCookie(name: string): string {
  if (typeof document === "undefined") return "";
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : "";
}

export class ApiError extends Error {
  status: number;
  detail: string;
  context: unknown;

  constructor(status: number, detail: string, context?: unknown) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.context = context;
  }
}

let unauthorizedHandler: (() => Promise<boolean>) | null = null;
let bearerTokenProvider: (() => string | null) | null = null;

export function setUnauthorizedHandler(handler: (() => Promise<boolean>) | null): void {
  unauthorizedHandler = handler;
}

export function setBearerTokenProvider(provider: (() => string | null) | null): void {
  bearerTokenProvider = provider;
}

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

// In-flight request dedup: key = method + url + body. Prevents duplicate
// concurrent requests for the same resource (e.g. multiple tabs/components
// fetching the same feed at the same time).
const inflightRequests = new Map<string, Promise<any>>();

function inflightKey(method: string, path: string, init: RequestInit): string {
  const body = init.body ? String(init.body) : "";
  return `${method}:${path}:${body}`;
}

function removeInflight(key: string) {
  inflightRequests.delete(key);
}

// Exponential backoff with jitter for retries. Base delay 1s, doubles each
// attempt, capped at 30s. Jitter is ±25% to prevent thundering herds.
function backoffDelay(attempt: number): number {
  const base = 1000; // 1s
  const delay = Math.min(base * Math.pow(2, attempt - 1), 30000);
  const jitter = delay * 0.25 * (Math.random() * 2 - 1);
  return Math.max(0, delay + jitter);
}

// Retryable HTTP status codes: 429 (rate limit), 502/503/504 (upstream errors).
// We do NOT retry on 400/401/403/404/409/422 as those won't change on retry.
const RETRYABLE_STATUS_CODES = new Set([429, 502, 503, 504]);

async function request<T>(path: string, init: RequestInit = {}, retry = true, networkRetried = false): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const bearer = bearerTokenProvider?.();
  if (bearer && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${bearer}`);
  const apiKey = getStoredApiKey();
  if (!bearer && apiKey && !headers.has("Authorization")) headers.set("X-API-Key", apiKey);
  if (UNSAFE_METHODS.has((init.method ?? "GET").toUpperCase())) {
    const csrf = getCookie(CSRF_COOKIE);
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  headers.set("Accept", "application/json");

  const method = (init.method ?? "GET").toUpperCase();
  const key = inflightKey(method, path, init);

  // Deduplicate identical concurrent requests.
  const inflight = inflightRequests.get(key);
  if (inflight) {
    return inflight as Promise<T>;
  }

  const requestPromise = (async (): Promise<T> => {
    let response: Response;
    try {
      response = await fetch(`${BASE_URL}${path}`, {
        ...init,
        headers,
        credentials: "include",
      });
    } catch (error) {
      removeInflight(key);
      // Free-tier backends sleep; a GET that fails on first contact usually
      // succeeds moments later once the instance is awake. Retry once.
      const method = (init.method ?? "GET").toUpperCase();
      if (!networkRetried && (method === "GET" || method === "HEAD")) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        return request<T>(path, init, retry, true);
      }
      throw new ApiError(
        0,
        import.meta.env.PROD
          ? "Cannot reach the MarketPulse API. The backend may be waking up or temporarily offline — wait a few seconds and try again."
          : "Cannot reach the MarketPulse API. Check VITE_API_BASE_URL and that the backend is running.",
        error,
      );
    }

    // Handle 401: attempt token refresh once, then retry.
    if (response.status === 401 && retry && !path.startsWith("/auth/") && unauthorizedHandler) {
      const refreshed = await unauthorizedHandler();
      if (refreshed) {
        removeInflight(key);
        return request<T>(path, init, false);
      }
      removeInflight(key);
      throw new ApiError(401, "Authentication failed", { status: 401, path });
    }

    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      let context: unknown;
      let retryAfter: number | null = null;
      try {
        const body = await response.json();
        const errorObject =
          body?.error && typeof body.error === "object" ? (body.error as Record<string, unknown>) : null;
        if (typeof body?.detail === "string" && body.detail.trim()) {
          detail = body.detail;
        } else if (Array.isArray(body?.detail)) {
          detail = body.detail
            .map((d: { msg?: string; loc?: (string | number)[] }) => {
              const field = Array.isArray(d?.loc) ? d.loc.filter((p) => p !== "body").slice(-1)[0] : undefined;
              return field ? `${String(field)}: ${d.msg ?? "invalid"}` : (d?.msg ?? "invalid");
            })
            .join("; ");
        } else if (errorObject && typeof errorObject.message === "string") {
          detail = errorObject.message;
        } else if (typeof body?.error === "string") {
          detail = `${body.error}: ${body.detail ?? ""}`;
        }
        context = errorObject ?? body?.context ?? body;
        // Read Retry-After header for 429 responses.
        const retryAfterHeader = response.headers.get("Retry-After");
        if (retryAfterHeader) {
          retryAfter = parseInt(retryAfterHeader, 10);
          if (isNaN(retryAfter)) retryAfter = null;
        }
      } catch {
        /* non-JSON error body */
      }

      // On 429, retry after Retry-After header or backoff.
      if (response.status === 429 && retry) {
        removeInflight(key);
        const delayMs = retryAfter ? retryAfter * 1000 : backoffDelay(1);
        await new Promise((resolve) => setTimeout(resolve, delayMs));
        return request<T>(path, init, false, true);
      }

      // On other retryable server errors, use exponential backoff.
      if (RETRYABLE_STATUS_CODES.has(response.status) && retry) {
        removeInflight(key);
        await new Promise((resolve) => setTimeout(resolve, backoffDelay(1)));
        return request<T>(path, init, false, true);
      }

      removeInflight(key);
      throw new ApiError(response.status, detail, context);
    }

    removeInflight(key);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  })();

  inflightRequests.set(key, requestPromise);
  requestPromise.finally(() => removeInflight(key));
  return requestPromise as Promise<T>;
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PATCH", body: JSON.stringify(body) }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
};

export function buildQuery(params: Record<string, unknown>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export const API_BASE_URL = BASE_URL;
