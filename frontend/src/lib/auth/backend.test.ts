import { describe, expect, it, vi } from "vitest";

import { BackendUnavailable, createAuthBackend } from "./backend";

const API = "http://backend.test:8000";
const USER = { id: "u1", email: "ana@example.com", role: "admin", tenant_id: "demo" };
const LOGIN_OUT = {
  access_token: "a.b.c",
  token_type: "bearer",
  expires_at: "2026-12-22T10:15:00Z",
  refresh_token: "r-1",
  refresh_expires_at: "2027-01-05T10:00:00+00:00",
  user: USER,
};

function backendAnswering(response: () => Response) {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => response());
  return { fetch, auth: createAuthBackend({ apiUrl: API, fetch }) };
}

function sent(fetch: ReturnType<typeof vi.fn<typeof globalThis.fetch>>) {
  const [url, init] = fetch.mock.calls[0] ?? [];
  return {
    url: String(url),
    method: init?.method,
    headers: new Headers(init?.headers),
    body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
  };
}

describe("createAuthBackend", () => {
  it("logs in and reads the pair with its expiry times", async () => {
    const { fetch, auth } = backendAnswering(() => Response.json(LOGIN_OUT));
    const result = await auth.logIn("ana@example.com", "secret pass phrase");

    expect(sent(fetch)).toMatchObject({
      url: `${API}/api/v1/auth/login`,
      method: "POST",
      body: { email: "ana@example.com", password: "secret pass phrase" },
    });
    expect(result).toEqual({
      ok: true,
      login: {
        accessToken: "a.b.c",
        accessExpiresAt: new Date("2026-12-22T10:15:00Z"),
        refreshToken: "r-1",
        refreshExpiresAt: new Date("2027-01-05T10:00:00Z"),
        user: USER,
      },
    });
  });

  it("sends the visitor's address with a login, when there is one", async () => {
    const withAddress = backendAnswering(() => Response.json(LOGIN_OUT));
    await withAddress.auth.logIn("a@b.test", "x", "203.0.113.7");
    expect(sent(withAddress.fetch).headers.get("x-forwarded-for")).toBe("203.0.113.7");

    const without = backendAnswering(() => Response.json(LOGIN_OUT));
    await without.auth.logIn("a@b.test", "x", null);
    expect(sent(without.fetch).headers.has("x-forwarded-for")).toBe(false);
  });

  it("hands a refused login back as the backend's answer", async () => {
    const refusal = Response.json({ type: "urn:kbbot:problem:rate-limited" }, { status: 429 });
    const { auth } = backendAnswering(() => refusal);
    expect(await auth.logIn("a@b.test", "x")).toEqual({ ok: false, response: refusal });
  });

  it("refreshes, and says null when the backend refuses the token", async () => {
    const ok = backendAnswering(() => Response.json(LOGIN_OUT));
    expect((await ok.auth.refresh("r-0"))?.refreshToken).toBe("r-1");
    expect(sent(ok.fetch).body).toEqual({ refresh_token: "r-0" });

    for (const status of [401, 422]) {
      const refused = backendAnswering(() => Response.json({}, { status }));
      expect(await refused.auth.refresh("used")).toBeNull();
    }
  });

  it("asks who an access token belongs to", async () => {
    const { fetch, auth } = backendAnswering(() => Response.json(USER));
    expect(await auth.me("a.b.c")).toEqual(USER);
    expect(sent(fetch).url).toBe(`${API}/api/v1/auth/me`);
    expect(sent(fetch).headers.get("authorization")).toBe("Bearer a.b.c");

    const refused = backendAnswering(() => Response.json({}, { status: 401 }));
    expect(await refused.auth.me("old")).toBeNull();
  });

  it("logs out with the refresh token", async () => {
    const { fetch, auth } = backendAnswering(() => new Response(null, { status: 204 }));
    await auth.logOut("r-1");
    expect(sent(fetch)).toMatchObject({
      url: `${API}/api/v1/auth/logout`,
      body: { refresh_token: "r-1" },
    });
  });

  it("says the backend is unavailable when it cannot be reached or fails", async () => {
    const down = createAuthBackend({
      apiUrl: API,
      fetch: async () => {
        throw new TypeError("fetch failed", { cause: new Error("connect ECONNREFUSED") });
      },
    });
    await expect(down.refresh("r")).rejects.toThrow(/cannot be reached.*ECONNREFUSED/);

    const failing = backendAnswering(() => new Response("oops", { status: 500 }));
    await expect(failing.auth.me("a")).rejects.toBeInstanceOf(BackendUnavailable);
    await expect(failing.auth.logIn("a@b.test", "x")).rejects.toBeInstanceOf(BackendUnavailable);

    const odd = backendAnswering(() => new Response("oops", { status: 429 }));
    await expect(odd.auth.refresh("r")).rejects.toBeInstanceOf(BackendUnavailable);
  });

  it("does not trust a login of the wrong shape", async () => {
    const { auth } = backendAnswering(() => Response.json({ ...LOGIN_OUT, expires_at: "soon" }));
    await expect(auth.logIn("a@b.test", "x")).rejects.toBeInstanceOf(BackendUnavailable);
    const strange = backendAnswering(() => Response.json({ ...USER, role: "owner" }));
    await expect(strange.auth.me("a")).rejects.toBeInstanceOf(BackendUnavailable);
  });
});
