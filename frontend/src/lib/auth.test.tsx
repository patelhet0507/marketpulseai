import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider, useAuth } from "@/lib/auth";
import { api, getCookie, getStoredApiKey, setUnauthorizedHandler } from "@/lib/api";

function Probe() {
  const { user, role, permissions } = useAuth();
  return (
    <div>
      <span data-testid="email">{user?.email ?? "anonymous"}</span>
      <span data-testid="role">{role ?? "none"}</span>
      <span data-testid="perms">{permissions.join(",")}</span>
    </div>
  );
}

describe("frontend authentication plumbing", () => {
  beforeEach(() => {
    document.cookie = "mp_csrf=csrf-token-123; path=/";
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setUnauthorizedHandler(null);
  });

  it("reads CSRF cookie", () => {
    expect(getCookie("mp_csrf")).toBe("csrf-token-123");
    expect(getCookie("mp_access")).toBe("");
  });

  it("sends credentials, CSRF header and never stores session tokens in localStorage", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ ok: true }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await api.post("/watchlists", { name: "Test" });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/api/watchlists");
    expect(init.credentials).toBe("include");
    expect((init.headers as Headers).get("X-CSRF-Token")).toBe("csrf-token-123");
    expect(localStorage.getItem("mp_access")).toBeNull();
    expect(getStoredApiKey()).toBe("");
  });

  it("loads profile from /auth/me and exposes permissions", async () => {
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (String(input).endsWith("/auth/config")) {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({ auth_required: true, registration_enabled: false }) });
      }
      if (String(input).endsWith("/auth/me")) {
        return Promise.resolve({
          ok: true, status: 200,
          json: async () => ({
            user: { id: "u1", email: "viewer@example.com", display_name: "V", role: "VIEWER", is_active: true, is_verified: true, created_at: "2026-01-01T00:00:00Z" },
            permissions: ["events:read", "watchlists:manage"],
            role: "VIEWER", session_id: "s1", auth_method: "cookie_access_token",
          }),
        });
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("email").textContent).toBe("viewer@example.com"));
    expect(screen.getByTestId("role").textContent).toBe("VIEWER");
    expect(screen.getByTestId("perms").textContent).toContain("watchlists:manage");
    expect(localStorage.getItem("mp_refresh")).toBeNull();
  });
});
