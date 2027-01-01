import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api";
import { describeError } from "@/lib/errors";

describe("describeError", () => {
  it("maps expired sessions to a re-auth message", () => {
    const d = describeError(new ApiError(401, "Invalid or expired access token"));
    expect(d.code).toBe("AUTH_SESSION_EXPIRED");
    expect(d.message).toMatch(/sign in again/i);
    expect(d.retryable).toBe(false);
  });

  it("maps 403 to permission denied", () => {
    const d = describeError(new ApiError(403, "Missing required permission: x"));
    expect(d.code).toBe("FORBIDDEN");
    expect(d.message).toMatch(/permission/i);
  });

  it("maps Angel One rate limits with area context", () => {
    const d = describeError(new ApiError(429, "rate limit exceeded"), { area: "angelone" });
    expect(d.code).toBe("ANGELONE_RATE_LIMITED");
    expect(d.message).toMatch(/Angel One/i);
    expect(d.retryable).toBe(true);
  });

  it("maps Angel One upstream auth failures", () => {
    const d = describeError(new ApiError(503, "Angel One authentication failed"), { area: "angelone" });
    expect(d.code).toBe("ANGELONE_AUTH_FAILED");
  });

  it("maps validation errors and keeps safe backend detail", () => {
    const d = describeError(new ApiError(422, "Field rsi: Input should be greater than 0"));
    expect(d.code).toBe("VALIDATION_ERROR");
    expect(d.message).toContain("rsi");
  });

  it("never leaks raw 500 internals and keeps a reference id", () => {
    const raw = 'Traceback (most recent call last): File "app/db.py", line 1\npsycopg.errors.UndefinedTable: relation "users" does not exist';
    const d = describeError(new ApiError(500, raw, { request_id: "req-abc-123" }));
    expect(d.code).toBe("INTERNAL_ERROR");
    expect(d.message).not.toMatch(/Traceback|psycopg|relation|app\/db\.py/);
    expect(d.reference).toBe("req-abc-123");
  });

  it("maps network failures to a wake-up hint", () => {
    const d = describeError(new ApiError(0, "Failed to fetch"));
    expect(d.code).toBe("NETWORK_UNAVAILABLE");
    expect(d.message).toMatch(/backend may be waking up|reach the server/i);
  });

  it("maps timeout errors", () => {
    const d = describeError(new Error("The operation was aborted due to timeout"));
    expect(d.code).toBe("REQUEST_TIMEOUT");
    expect(d.retryable).toBe(true);
  });

  it("uses area-specific fallbacks for scalper", () => {
    const d = describeError(new ApiError(500, "boom"), { area: "scalper" });
    expect(d.message).toMatch(/screener/i);
  });

  it("extracts correlation id from nested error body", () => {
    const d = describeError(new ApiError(502, "bad gateway", { error: { request_id: "corr-xyz" } }));
    expect(d.reference).toBe("corr-xyz");
  });

  it("covers the remaining HTTP categories with stable codes", () => {
    expect(describeError(new ApiError(400, "Bad request")).code).toBe("VALIDATION_ERROR");
    expect(describeError(new ApiError(404, "Not found")).code).toBe("NOT_FOUND");
    expect(describeError(new ApiError(409, "Duplicate name")).code).toBe("CONFLICT");
    expect(describeError(new ApiError(502, "Bad gateway")).code).toBe("UPSTREAM_UNAVAILABLE");
    expect(describeError(new ApiError(504, "Gateway timeout")).code).toBe("UPSTREAM_UNAVAILABLE");
  });

  it("maps instrument-not-found with an exchange-aware message", () => {
    const d = describeError(new ApiError(404, "Symbol not found in Angel One instrument master"), { area: "angelone" });
    expect(d.code).toBe("INSTRUMENT_NOT_FOUND");
    expect(d.message).toMatch(/exchange|instrument/i);
  });

  it("never shows raw secret-bearing backend detail for 5xx", () => {
    const d = describeError(new ApiError(503, "ANGELONE_API_KEY=sk-live-1234567890 failed"));
    expect(d.message).not.toContain("sk-live");
  });
});
