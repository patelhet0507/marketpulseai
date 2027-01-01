import { describe, expect, it } from "vitest";
import { cleanQuery, countQueryConditions } from "@/components/scalper/query-builder";
import type { QueryNode } from "@/lib/market-tools";

describe("query builder helpers", () => {
  it("counts conditions across nested groups", () => {
    const node: QueryNode = {
      op: "AND",
      conditions: [{ field: "rsi", op: "gt", value: 50 }],
      groups: [
        {
          op: "OR",
          conditions: [
            { field: "avg_roe_5y", op: "gt", value: 15 },
            { field: "relative_volume", op: "gt", value: 2 },
          ],
          groups: [],
        },
      ],
    };
    expect(countQueryConditions(node)).toBe(3);
  });

  it("drops incomplete conditions and empty groups", () => {
    const node: QueryNode = {
      op: "AND",
      conditions: [
        { field: "rsi", op: "gt", value: 50 },
        { field: "vwap", op: "gt", value: "" as unknown as number },
      ],
      groups: [
        { op: "OR", conditions: [{ field: "rsi", op: "lt", value: null as unknown as number }], groups: [] },
      ],
    };
    const cleaned = cleanQuery(node);
    expect(cleaned).not.toBeNull();
    expect(cleaned?.conditions).toHaveLength(1);
    expect(cleaned?.groups).toHaveLength(0);
  });

  it("returns null when nothing complete remains", () => {
    expect(cleanQuery({ op: "AND", conditions: [], groups: [] })).toBeNull();
    expect(cleanQuery(null)).toBeNull();
  });

  it("preserves between value tuples", () => {
    const node: QueryNode = {
      op: "AND",
      conditions: [{ field: "market_cap_cr", op: "between", value: [4000, 12000] }],
      groups: [],
    };
    const cleaned = cleanQuery(node);
    expect(cleaned?.conditions?.[0]?.value).toEqual([4000, 12000]);
  });
});
