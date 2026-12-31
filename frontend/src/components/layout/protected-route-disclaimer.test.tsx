import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProtectedRoute } from "@/components/layout/protected-route";
import { AuthProvider } from "@/lib/auth";
import { setUnauthorizedHandler } from "@/lib/api";

function renderApp() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <AuthProvider>
        <Routes>
          <Route element={<ProtectedRoute />}>
            <Route path="/" element={<div>Dashboard content</div>} />
          </Route>
          <Route path="/login" element={<div>Login page</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

function stubApi(acknowledged: boolean) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((input: string) => {
      const url = String(input);
      if (url.endsWith("/auth/config")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ auth_required: true, registration_enabled: true }),
        });
      }
      if (url.endsWith("/auth/me")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            user: {
              id: "u1",
              email: "viewer@example.com",
              display_name: "V",
              role: "VIEWER",
              is_active: true,
              is_verified: true,
              created_at: "2026-01-01T00:00:00Z",
            },
            permissions: [],
            role: "VIEWER",
            session_id: "s1",
            auth_method: "cookie_access_token",
            disclaimer_acknowledged: acknowledged,
            disclaimer_version: "1",
          }),
        });
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    }),
  );
}

describe("ProtectedRoute SEBI disclaimer gate", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setUnauthorizedHandler(null);
  });

  it("blocks the dashboard until the current login acknowledges", async () => {
    stubApi(false);
    renderApp();
    await waitFor(() => expect(screen.getByRole("dialog")).toBeInTheDocument());
    expect(screen.queryByText("Dashboard content")).toBeNull();
    expect(screen.getByText(/Please consult a SEBI-registered professional/)).toBeInTheDocument();
  });

  it("allows the dashboard once this login has acknowledged", async () => {
    stubApi(true);
    renderApp();
    await waitFor(() => expect(screen.getByText("Dashboard content")).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
