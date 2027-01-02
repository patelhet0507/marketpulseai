import { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ToastProvider, useToast } from "@/components/feedback/toast";
import { ConfirmProvider, useConfirm } from "@/components/feedback/modal";
import { ErrorBoundary, getErrorByReference } from "@/components/feedback/error-boundary";

function ToastHarness() {
  const toast = useToast();
  return (
    <div>
      <button type="button" onClick={() => toast.success("Saved", "Watchlist updated")}>ok</button>
      <button type="button" onClick={() => toast.error("Failed", "Could not save")}>err</button>
      <button type="button" onClick={() => toast.success("Saved", "Watchlist updated")}>ok-again</button>
    </div>
  );
}

describe("Toast system", () => {
  it("renders toasts with title and description and dismisses them", async () => {
    render(
      <ToastProvider>
        <ToastHarness />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText("ok"));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(screen.getByText("Watchlist updated")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Dismiss notification" }));
    await waitFor(() => expect(screen.queryByText("Saved")).not.toBeInTheDocument());
  });

  it("deduplicates repeated identical toasts instead of stacking duplicates", async () => {
    render(
      <ToastProvider>
        <ToastHarness />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText("ok"));
    fireEvent.click(screen.getByText("ok-again"));
    await waitFor(() => expect(screen.getAllByText("Saved").length).toBe(1));
  });

  it("stacks different toast variants", async () => {
    render(
      <ToastProvider>
        <ToastHarness />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText("ok"));
    fireEvent.click(screen.getByText("err"));
    expect(await screen.findByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
  });
});

function ConfirmHarness({ onConfirm }: { onConfirm?: () => Promise<void> | void }) {
  const { confirm } = useConfirm();
  const [result, setResult] = useState<string>("none");
  return (
    <div>
      <button
        type="button"
        onClick={async () => {
          const ok = await confirm({
            title: "Delete this watchlist?",
            description: "This cannot be undone.",
            confirmLabel: "Delete Watchlist",
            tone: "danger",
            onConfirm,
          });
          setResult(ok ? "confirmed" : "cancelled");
        }}
      >
        open
      </button>
      <span data-testid="result">{result}</span>
    </div>
  );
}

describe("Confirm dialog", () => {
  it("cancels via the cancel button and resolves false", async () => {
    render(
      <ToastProvider>
        <ConfirmProvider>
          <ConfirmHarness />
        </ConfirmProvider>
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText("open"));
    expect(await screen.findByText("Delete this watchlist?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByTestId("result").textContent).toBe("cancelled"));
  });

  it("runs the async action, shows pending state and resolves true", async () => {
    const onConfirm = vi.fn(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
    render(
      <ToastProvider>
        <ConfirmProvider>
          <ConfirmHarness onConfirm={onConfirm} />
        </ConfirmProvider>
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText("open"));
    const confirmButton = await screen.findByRole("button", { name: /Delete Watchlist/i });
    fireEvent.click(confirmButton);
    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByTestId("result").textContent).toBe("confirmed"));
  });

  it("closes on Escape when not busy", async () => {
    render(
      <ToastProvider>
        <ConfirmProvider>
          <ConfirmHarness />
        </ConfirmProvider>
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText("open"));
    const dialog = await screen.findByRole("dialog");
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByText("Delete this watchlist?")).not.toBeInTheDocument());
  });
});

function Bomb({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) throw new Error("SECRET_STACK_DETAIL");
  return <p>healthy content</p>;
}

describe("ErrorBoundary", () => {
  // Silence expected React error output in test logs.
  const spy = vi.spyOn(console, "error").mockImplementation(() => undefined);

  it("shows a safe fallback with reference and never renders the raw error", () => {
    render(
      <ErrorBoundary scope="test">
        <Bomb shouldThrow={true} />
      </ErrorBoundary>,
    );
    expect(screen.getByText(/unexpected problem/i)).toBeInTheDocument();
    expect(screen.getByText(/Reference:/)).toBeInTheDocument();
    expect(screen.queryByText("SECRET_STACK_DETAIL")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Try again/i })).toBeInTheDocument();
    spy.mockRestore();
  });

  it("renders children when healthy", () => {
    render(
      <ErrorBoundary>
        <Bomb shouldThrow={false} />
      </ErrorBoundary>,
    );
    expect(screen.getByText("healthy content")).toBeInTheDocument();
  });

  it("persists errors to localStorage with diagnostic reference", () => {
    render(
      <ErrorBoundary scope="test">
        <Bomb shouldThrow={true} />
      </ErrorBoundary>,
    );
    expect(screen.getByText(/unexpected problem/i)).toBeInTheDocument();

    const referenceEl = screen.getByText(/Reference:/);
    const referenceText = referenceEl.textContent ?? "";
    const reference = referenceText.replace("Reference: ", "").trim();
    expect(reference).toMatch(/^UI-TEST-/);

    const stored = getErrorByReference(reference);
    expect(stored).not.toBeNull();
    expect(stored?.reference).toBe(reference);
    expect(stored?.scope).toBe("test");
    expect(stored?.errorName).toBe("Error");
    expect(stored?.message).not.toContain("SECRET_STACK_DETAIL");
    expect(stored?.message).toContain("[REDACTED]");
  });

  it("sanitizes secrets from stored error messages", () => {
    render(
      <ErrorBoundary scope="secrets">
        <Bomb shouldThrow={true} />
      </ErrorBoundary>,
    );

    const stored = getErrorByReference(screen.getByText(/Reference:/).textContent.replace("Reference: ", "").trim());
    expect(stored).not.toBeNull();
    expect(stored?.message).not.toContain("SECRET_STACK_DETAIL");
    expect(stored?.message).toContain("[REDACTED]");
  });

  it("returns null for unknown reference", () => {
    expect(getErrorByReference("UI-TEST-NONEXISTENT")).toBeNull();
  });
});
