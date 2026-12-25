import { describe, expect, it } from "vitest";
import {
  directionTone,
  formatChangePct,
  formatPercent,
  formatSignedPercent,
  impactRank,
  relativeTime,
  titleCase,
} from "@/lib/utils";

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

  it("formats percent-point index changes without rescaling", () => {
    expect(formatChangePct(1.234)).toBe("+1.23%");
    expect(formatChangePct(-0.5)).toBe("-0.50%");
    expect(formatChangePct(0)).toBe("0.00%");
    expect(formatChangePct(null)).toBe("—");
  });

  it("renders future relative times as 'in …', never negative 'ago'", () => {
    const in30m = new Date(Date.now() + 30 * 60000).toISOString();
    const in3h = new Date(Date.now() + 3 * 3600000).toISOString();
    const ago3h = new Date(Date.now() - 3 * 3600000).toISOString();
    expect(relativeTime(in30m)).toBe("in 30m");
    expect(relativeTime(in3h)).toBe("in 3h");
    expect(relativeTime(ago3h)).toBe("3h ago");
    expect(relativeTime(null)).toBe("never");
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
