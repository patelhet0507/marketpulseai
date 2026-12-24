/**
 * Optional Google AI Studio Node adapter.
 *
 * AI Studio Build may provide a React frontend plus a Node.js runtime. That
 * runtime cannot execute Python. This adapter is a thin, allowlisted proxy to
 * the separately deployed FastAPI backend. It contains NO business logic, NO
 * database access and NO AI inference.
 *
 * Security properties:
 * - The application API key is injected server-side (env), never shipped to JS.
 * - Client Authorization/Cookie/X-API-Key headers are dropped.
 * - Only allowlisted API paths are proxied; worker/token endpoints are blocked.
 * - CORS is limited to ALLOWED_ORIGIN.
 * - Bodies are size-limited and requests time out.
 *
 * Run:  node server.mjs
 * Env:  MARKETPULSE_API_URL, MARKETPULSE_API_KEY, ALLOWED_ORIGIN, PORT
 */
import http from "node:http";

const PORT = Number(process.env.PORT || 8787);
const API_URL = (process.env.MARKETPULSE_API_URL || "http://localhost:8000").replace(/\/$/, "");
const API_KEY = process.env.MARKETPULSE_API_KEY || "";
const ALLOWED_ORIGIN = process.env.ALLOWED_ORIGIN || "http://localhost:5173";
const MAX_BODY_BYTES = 2 * 1024 * 1024;
const TIMEOUT_MS = 45_000;

const ALLOWED_PREFIXES = [
  "/api/health",
  "/api/overview",
  "/api/events",
  "/api/exchanges",
  "/api/instruments",
  "/api/markets",
  "/api/predictions",
  "/api/accuracy",
  "/api/backtests",
  "/api/sources",
  "/api/ingestion",
  "/api/ml/jobs",
  "/api/ml/status",
  "/api/ml/models",
  "/api/ml/metrics",
  "/api/ml/experiments",
  "/api/ml/adapters",
  "/api/watchlists",
  "/api/notifications",
  "/api/settings",
  "/api/audit",
];

// Worker-only endpoints require an experiment bearer token and must never be
// reachable through this dashboard proxy.
const DENIED_PATTERNS = [
  /^\/api\/ml\/jobs\/next/,
  /^\/api\/ml\/jobs\/[^/]+\/result/,
  /^\/api\/ml\/heartbeat/,
  /^\/api\/ml\/models\/register/,
];

function isAllowed(pathname) {
  if (!ALLOWED_PREFIXES.some((prefix) => pathname.startsWith(prefix))) return false;
  return !DENIED_PATTERNS.some((pattern) => pattern.test(pathname));
}

function corsHeaders() {
  return {
    "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
    "Access-Control-Allow-Methods": "GET,POST,PATCH,PUT,DELETE,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Accept",
    "Access-Control-Max-Age": "600",
    Vary: "Origin",
  };
}

function sendJson(res, status, body) {
  const headers = { "Content-Type": "application/json", ...corsHeaders() };
  res.writeHead(status, headers);
  res.end(JSON.stringify(body));
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on("data", (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        reject(new Error("Request body too large"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.method === "OPTIONS") {
      res.writeHead(204, corsHeaders());
      res.end();
      return;
    }
    const url = new URL(req.url, `http://${req.headers.host || "localhost"}`);
    if (!isAllowed(url.pathname)) {
      sendJson(res, 403, {
        detail: "Path is not allowed through the AI Studio adapter (worker endpoints are blocked).",
      });
      return;
    }

    const headers = { Accept: req.headers.accept || "application/json" };
    if (req.headers["content-type"]) headers["Content-Type"] = req.headers["content-type"];
    if (API_KEY) headers["X-API-Key"] = API_KEY;

    const body = ["GET", "HEAD", "OPTIONS"].includes(req.method) ? undefined : await readBody(req);
    const upstream = await fetch(`${API_URL}${url.pathname}${url.search}`, {
      method: req.method,
      headers,
      body,
      signal: AbortSignal.timeout(TIMEOUT_MS),
      redirect: "manual",
    });

    const responseHeaders = { ...corsHeaders() };
    const contentType = upstream.headers.get("content-type");
    if (contentType) responseHeaders["Content-Type"] = contentType;
    for (const header of ["retry-after", "x-ratelimit-limit"]) {
      const value = upstream.headers.get(header);
      if (value) responseHeaders[header] = value;
    }
    res.writeHead(upstream.status, responseHeaders);
    res.end(Buffer.from(await upstream.arrayBuffer()));
    console.log(`${req.method} ${url.pathname} -> ${upstream.status}`);
  } catch (error) {
    const timedOut = error?.name === "TimeoutError";
    sendJson(res, timedOut ? 504 : 502, {
      detail: timedOut ? "Upstream API timed out" : `Adapter error: ${String(error?.message || error).slice(0, 300)}`,
    });
  }
});

server.listen(PORT, () => {
  console.log(`AI Studio adapter listening on :${PORT} -> ${API_URL}`);
  console.log(`API key injected: ${API_KEY ? "yes" : "no (development open mode?)"}`);
  console.log(`Allowed origin: ${ALLOWED_ORIGIN}`);
});
