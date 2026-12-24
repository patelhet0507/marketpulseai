import { describe, expect, it } from "vitest";
import { directionTone, formatPercent, formatSignedPercent, impactRank, titleCase } from "@/lib/utils";

describe("formatters", () => {
  it("formats probabilities as percentages", () => {
    expect(formatPercent(0.534)).toBe("53.4%");
    expect(formatPercent(null)).toBe("—");
  });

  it("formats signed returns", () => {
    expect(formatSignedPercent(0.0123)).toBe("+1.23%");
    expect(formatSignedPercent(-0.02)).toBe("-2.00%");
    expect(formatSignedPercent(undefined)).toBe("—");
  });

  it("humanizes taxonomy keys", () => {
    expect(titleCase("earnings_surprise")).toBe("Earnings Surprise");
    expect(titleCase(null)).toBe("—");
  });

  it("maps directions and impact ordering", () => {
    expect(directionTone("bullish")).toBe("bull");
    expect(directionTone("bearish")).toBe("bear");
    expect(directionTone("uncertain")).toBe("neutral");
    expect(impactRank("critical")).toBeGreaterThan(impactRank("low"));
  });
});
