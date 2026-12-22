import { describe, expect, it } from "vitest";

import { readEnv } from "./env";

describe("readEnv", () => {
  it("has defaults for local development, also for empty values", () => {
    const defaults = { KBBOT_API_URL: "http://127.0.0.1:8000" };
    expect(readEnv({})).toEqual(defaults);
    expect(readEnv({ KBBOT_API_URL: " " })).toEqual(defaults);
  });

  it("removes the slash at the end of the address", () => {
    expect(readEnv({ KBBOT_API_URL: "https://api.example/kb//" }).KBBOT_API_URL).toBe(
      "https://api.example/kb",
    );
  });

  it("names a wrong setting", () => {
    expect(() => readEnv({ KBBOT_API_URL: "ftp://x" })).toThrow(/env\.local[^]*KBBOT_API_URL/);
    expect(() => readEnv({ KBBOT_API_URL: "localhost:8000" })).toThrow("KBBOT_API_URL");
  });
});
