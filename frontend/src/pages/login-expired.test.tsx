import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import LoginPage from "@/pages/login-page";

vi.mock("@/lib/auth", () => ({
  useAuth: () => ({
    config: { auth_required: true },
    user: null,
    loading: false,
    login: vi.fn(),
  }),
}));

describe("Login page session-expired notice", () => {
  it("shows the re-authentication warning when redirected with expired=true", () => {
    render(
      <MemoryRouter initialEntries={[{ pathname: "/login", state: { expired: true } }]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/session expired/i);
  });

  it("does not show the warning on a normal visit", () => {
    render(
      <MemoryRouter initialEntries={["/login"]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
