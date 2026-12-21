import { describe, expect, it } from "vitest";

import { dictionaries, pickLanguage } from "./language";

describe("pickLanguage", () => {
  it.each([
    ["bn", "en-US,en;q=0.9", "bn"], // the choice wins
    ["fr", "bn", "bn"], // an unknown choice does not count
    [undefined, "bn-BD,bn;q=0.9,en;q=0.8", "bn"],
    [undefined, "en-US,en;q=0.9,bn;q=0.8", "en"],
    [undefined, "en;q=0.5, bn;q=0.7", "bn"], // by preference, not by order
    [undefined, "de-DE,bn;q=0.3", "bn"],
    [undefined, "bn;q=0,de", "en"], // q=0 means "not this one"
    [undefined, "*", "en"],
    [undefined, ";;q=,,", "en"],
    [undefined, null, "en"],
  ] as const)("cookie %s, browser %s: %s", (cookie, browser, expected) => {
    expect(pickLanguage(cookie, browser)).toBe(expected);
  });
});

function texts(value: unknown, path = ""): [string, string][] {
  return typeof value === "string"
    ? [[path, value]]
    : Object.entries(value as object).flatMap(([key, child]) => texts(child, `${path}.${key}`));
}

it("has a real Bangla text for every English one", () => {
  const english = texts(dictionaries.en);
  const bangla = new Map(texts(dictionaries.bn));
  expect([...bangla.keys()]).toEqual(english.map(([path]) => path));
  for (const [path] of english) expect(bangla.get(path), path).toMatch(/[\u0980-\u09ff]/);
});
