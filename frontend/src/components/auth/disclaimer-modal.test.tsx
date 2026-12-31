import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DisclaimerModal } from "@/components/auth/disclaimer-modal";

const acknowledgeDisclaimer = vi.fn();
const logout = vi.fn();

vi.mock("@/lib/auth", () => ({
  useAuth: () => ({ acknowledgeDisclaimer, logout }),
}));

describe("SEBI DisclaimerModal", () => {
  beforeEach(() => {
    acknowledgeDisclaimer.mockReset().mockResolvedValue(undefined);
    logout.mockReset().mockResolvedValue(undefined);
  });

  it("shows the exact SEBI text and keeps Continue disabled until acknowledged", async () => {
    render(
      <MemoryRouter>
        <DisclaimerModal />
      </MemoryRouter>,
    );

    expect(screen.getByText("Disclaimer")).toBeInTheDocument();
    expect(
      screen.getByText(/We are not registered with the Securities and Exchange Board of India \(SEBI\)/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Please consult a SEBI-registered professional before making any investment decisions\./),
    ).toBeInTheDocument();

    const button = screen.getByRole("button", { name: "I Acknowledge & Continue" });
    expect(button).toBeDisabled();

    const checkbox = screen.getByRole("checkbox", { name: /I have read and understand/i });
    expect(checkbox).not.toBeChecked();
    fireEvent.click(checkbox);
    expect(button).toBeEnabled();

    fireEvent.click(button);
    await waitFor(() => expect(acknowledgeDisclaimer).toHaveBeenCalledTimes(1));
  });

  it("cannot be dismissed with Escape and has no close button", () => {
    render(
      <MemoryRouter>
        <DisclaimerModal />
      </MemoryRouter>,
    );
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /close/i })).toBeNull();
  });
});
