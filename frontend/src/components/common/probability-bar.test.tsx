import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ProbabilityBar } from "@/components/common/probability-bar";

describe("ProbabilityBar", () => {
  it("exposes the distribution accessibly and normalizes display", () => {
    render(<ProbabilityBar bullish={0.5} bearish={0.3} neutral={0.2} showLegend />);
    const bar = screen.getByRole("img");
    expect(bar).toHaveAttribute(
      "aria-label",
      "Bullish 50.0%, Bearish 30.0%, Neutral 20.0%",
    );
    expect(screen.getByText(/Bull 50%/)).toBeInTheDocument();
    expect(screen.getByText(/Bear 30%/)).toBeInTheDocument();
    expect(screen.getByText(/Neutral 20%/)).toBeInTheDocument();
  });
});
