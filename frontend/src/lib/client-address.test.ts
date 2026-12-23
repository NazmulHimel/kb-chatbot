import { describe, expect, it } from "vitest";

import { forwardedFor } from "./client-address";

const headers = (value?: string) =>
  new Headers(value === undefined ? {} : { "x-forwarded-for": value });

describe("forwardedFor", () => {
  it.each([
    ["203.0.113.7", "203.0.113.7"],
    [" 203.0.113.7 , 10.0.0.1 ", "203.0.113.7 , 10.0.0.1"],
    ["2001:db8::1", "2001:db8::1"],
    ["[2001:db8::1], 127.0.0.1", "[2001:db8::1], 127.0.0.1"],
  ])("keeps a list of addresses: %j", (value, expected) => {
    expect(forwardedFor(headers(value))).toBe(expected);
  });

  it.each([
    [undefined],
    [""],
    ["  "],
    ["evil.example"],
    ["1.2.3.4;x"],
    ["1.2.3.4,"],
    ["1".repeat(513)],
  ])("drops %j", (value) => {
    expect(forwardedFor(headers(value))).toBeNull();
  });
});
