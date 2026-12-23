import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./problem";
import { preload, serverApi } from "./server";

const cookies = vi.hoisted(() => new Map<string, { value: string }>());
vi.mock("next/headers", () => ({ cookies: async () => cookies }));
vi.mock("@/lib/env", () => ({ env: () => ({ KBBOT_API_URL: "http://backend.test:8000" }) }));

beforeEach(() => cookies.clear());

function backend(answer: Response) {
  const fetch = vi.fn<(request: Request, init?: RequestInit) => Promise<Response>>(
    async () => answer,
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("serverApi", () => {
  it("asks the backend itself, with the visitor's login and without a cache", async () => {
    cookies.set("kbbot_access", { value: "a.b.c" });
    const fetch = backend(Response.json({ items: [] }));
    const api = await serverApi();
    await expect(preload(api.GET("/api/v1/sources"))).resolves.toEqual({ items: [] });
    const [request, init] = fetch.mock.calls[0]!;
    expect(request.url).toBe("http://backend.test:8000/api/v1/sources");
    expect(request.headers.get("authorization")).toBe("Bearer a.b.c");
    expect(init?.cache).toBe("no-store");
    expect(init?.signal).toBeInstanceOf(AbortSignal);
  });

  it("sends no login if there is none", async () => {
    const fetch = backend(Response.json({ items: [] }));
    await (await serverApi()).GET("/api/v1/sources");
    expect(fetch.mock.calls[0]![0].headers.has("authorization")).toBe(false);
  });
});

describe("preload", () => {
  it("gives nothing instead of failing, and writes it to the log", async () => {
    const log = vi.spyOn(process.stderr, "write").mockReturnValue(true);
    const refused = { error: {}, response: new Response(null, { status: 503 }) };
    await expect(preload(Promise.resolve(refused))).resolves.toBeUndefined();
    await expect(preload(Promise.reject(new TypeError("down")))).resolves.toBeUndefined();
    expect(log.mock.calls.join()).toContain(new ApiError(503, {}).message);
    expect(log.mock.calls.join()).toContain("down");
  });
});
