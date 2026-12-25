import { describe, expect, it } from "vitest";

import { filterQuery, readFilter, writeFilter } from "./conversation-filter";

const read = (search: string) => readFilter(new URLSearchParams(search));

describe("the filter in the address", () => {
  it("comes back as it was written", () => {
    const filter = {
      q: "ফেরত & more",
      route: "sql",
      outcome: "unknown",
      rating: "down",
      days: 30,
    } as const;
    expect(read(writeFilter(filter))).toEqual(filter);
    expect(writeFilter({})).toBe("");
  });

  it("ignores what is not a filter", () => {
    expect(writeFilter(read("?q=%20&route=nope&outcome=&rating=UP&days=5&limit=1"))).toBe("");
    expect(read(`?q=${"x".repeat(300)}`).q).toHaveLength(200);
  });

  it("turns the period into a time for the backend", () => {
    const now = Date.parse("2026-12-20T10:00:00Z");
    expect(filterQuery({ q: "a", days: 7 }, now)).toEqual({
      q: "a",
      since: "2026-12-13T10:00:00.000Z",
    });
    expect(filterQuery({ route: "rag" }, now).since).toBeUndefined();
  });
});
