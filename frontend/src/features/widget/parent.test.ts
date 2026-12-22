import { describe, expect, it } from "vitest";

import { isMessage, parentOrigin } from "./parent";

describe("parentOrigin", () => {
  it.each([
    ["https://shop.example", "https://shop.example"],
    ["http://127.0.0.1:8080", "http://127.0.0.1:8080"],
    ["https://shop.example/", null], // an address, not an origin
    ["https://shop.example/page", null],
    ["javascript:alert(1)", null],
    ["data:text/html,hi", null],
    ["file:///C:/shop.html", null],
    ["*", null],
    ["", null],
    [undefined, null],
    [["https://a.example", "https://b.example"], null],
  ])("reads %j as %s", (value, origin) => {
    expect(parentOrigin(value)).toBe(origin);
  });
});

describe("isMessage", () => {
  it.each([
    [{ type: "kbbot:close" }, true],
    [{ type: "other" }, false],
    ["kbbot:close", false],
    [null, false],
  ])("%j", (data, expected) => {
    expect(isMessage(data, "kbbot:close")).toBe(expected);
  });
});
