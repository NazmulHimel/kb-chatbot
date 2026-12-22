import { describe, expect, it, vi } from "vitest";

import { frameAncestors, NO_FRAMING } from "./widget-frame";

const API = "http://backend.test:8000";
const KEY = "wk_0123456789abcdefghij";

function backend(response: () => Response | Promise<Response>) {
  return vi.fn<typeof fetch>(async () => response());
}

function quiet() {
  return vi.spyOn(process.stderr, "write").mockReturnValue(true);
}

describe("frameAncestors", () => {
  it("allows the key's sites, as the backend says", async () => {
    const fetch = backend(() =>
      Response.json({ allowed_origins: ["https://shop.example", "http://localhost:3000"] }),
    );
    expect(await frameAncestors(KEY, { apiUrl: API, fetch })).toBe(
      "frame-ancestors https://shop.example http://localhost:3000",
    );
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe(`${API}/api/v1/widget/keys/${KEY}`);
    expect(init?.signal).toBeInstanceOf(AbortSignal);
  });

  it.each([
    [null],
    [""],
    ["wk_short"],
    ["wk_0123456789abcdefghij/../x"],
    ["other_0123456789abcdefghij"],
  ])("allows no site for %j, without asking", async (key) => {
    const fetch = backend(() => Response.json({ allowed_origins: ["https://shop.example"] }));
    expect(await frameAncestors(key, { apiUrl: API, fetch })).toBe(NO_FRAMING);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("allows no site for a key that is unknown or turned off", async () => {
    const stderr = quiet();
    const fetch = backend(() => Response.json({ status: 404 }, { status: 404 }));
    expect(await frameAncestors(KEY, { apiUrl: API, fetch })).toBe(NO_FRAMING);
    expect(stderr).not.toHaveBeenCalled(); // nothing is wrong with this server
  });

  it.each([
    ["the backend cannot be reached", () => Promise.reject(new Error("connect ECONNREFUSED"))],
    ["the backend fails", () => Response.json({}, { status: 500 })],
    ["the answer is not JSON", () => new Response("<html>")],
    ["no site is listed", () => Response.json({ allowed_origins: [] })],
    ["a site adds a source", () => Response.json({ allowed_origins: ["https://a.example *"] })],
    [
      "a site adds a directive",
      () => Response.json({ allowed_origins: ["https://a.example;script-src *"] }),
    ],
    ["a site is a wildcard", () => Response.json({ allowed_origins: ["*"] })],
    ["a site has a path", () => Response.json({ allowed_origins: ["https://a.example/x"] })],
    ["a site is another scheme", () => Response.json({ allowed_origins: ["javascript:x"] })],
  ])("allows no site when %s", async (_, response) => {
    const stderr = quiet();
    expect(await frameAncestors(KEY, { apiUrl: API, fetch: backend(response) })).toBe(NO_FRAMING);
    expect(stderr).toHaveBeenCalledOnce();
  });

  it("allows no site when the backend takes too long", async () => {
    quiet();
    const fetch = vi.fn<typeof globalThis.fetch>(
      (_, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        }),
    );
    expect(await frameAncestors(KEY, { apiUrl: API, fetch, timeoutMs: 10 })).toBe(NO_FRAMING);
  });
});
