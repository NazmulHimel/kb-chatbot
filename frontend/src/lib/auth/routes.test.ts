import { describe, expect, it, vi } from "vitest";

import type { AuthBackend, Login, LoginResult } from "./backend";
import { BackendUnavailable } from "./backend";
import { type AuthRouteDeps, logIn, logOut, refreshThenGo } from "./routes";

const NOW = new Date("2026-12-22T10:00:00Z");
const USER = { id: "u1", email: "ana@example.com", role: "user", tenant_id: "demo" } as const;
const LOGIN: Login = {
  accessToken: "access-1",
  accessExpiresAt: new Date("2026-12-22T10:15:00Z"),
  refreshToken: "refresh-1",
  refreshExpiresAt: new Date("2027-01-05T10:00:00Z"),
  user: USER,
};

function deps(
  backend: Partial<AuthBackend> = {},
  refresh = vi.fn<(token: string) => Promise<Login | null>>(async () => LOGIN),
) {
  const full: AuthBackend = {
    logIn: vi.fn(async (): Promise<LoginResult> => ({ ok: true, login: LOGIN })),
    refresh: vi.fn(async () => LOGIN),
    logOut: vi.fn(async () => {}),
    me: vi.fn(async () => USER),
    ...backend,
  };
  return { backend: full, refresh, now: () => NOW } satisfies AuthRouteDeps;
}

const post = (path: string, body: unknown, headers: Record<string, string> = {}) =>
  new Request(`http://site.test/api/auth/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", "sec-fetch-site": "same-origin", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });

const get = (url: string, cookie?: string) =>
  new Request(url, { headers: cookie ? { cookie } : {} });

describe("logIn", () => {
  it("stores the tokens in cookies and gives the page only the user", async () => {
    const d = deps();
    const response = await logIn(post("login", { email: "ana@example.com", password: "pw" }), d);

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ user: USER });
    expect(response.headers.getSetCookie()).toEqual([
      "kbbot_access=access-1; Path=/; Max-Age=870; HttpOnly; SameSite=Lax",
      "kbbot_refresh=refresh-1; Path=/; Max-Age=1209600; HttpOnly; SameSite=Lax",
    ]);
    expect(d.backend.logIn).toHaveBeenCalledWith("ana@example.com", "pw", null);
  });

  it("passes the visitor's address on for the per-address limit", async () => {
    const d = deps();
    const body = { email: "ana@example.com", password: "pw" };
    await logIn(post("login", body, { "x-forwarded-for": "198.51.100.4" }), d);
    expect(d.backend.logIn).toHaveBeenCalledWith("ana@example.com", "pw", "198.51.100.4");
  });

  it("passes the backend's refusal on, with Retry-After and without its other headers", async () => {
    const refusal = new Response('{"type":"urn:kbbot:problem:rate-limited"}', {
      status: 429,
      headers: {
        "content-type": "application/problem+json",
        "retry-after": "4",
        "set-cookie": "x=1",
        "www-authenticate": "Bearer",
      },
    });
    const d = deps({ logIn: async () => ({ ok: false, response: refusal }) });
    const response = await logIn(post("login", { email: "a@b.test", password: "pw" }), d);

    expect(response.status).toBe(429);
    expect(Object.fromEntries(response.headers)).toEqual({
      "content-type": "application/problem+json",
      "retry-after": "4",
    });
    expect(await response.text()).toBe('{"type":"urn:kbbot:problem:rate-limited"}');
  });

  it.each([
    ["not JSON", "email=a"],
    ["no password", { email: "a@b.test" }],
    ["an empty password", { email: "a@b.test", password: "" }],
    ["a password too long", { email: "a@b.test", password: "x".repeat(129) }],
    ["a number for an e-mail", { email: 7, password: "pw" }],
  ])("refuses %s without asking the backend", async (_name, body) => {
    const d = deps();
    const response = await logIn(post("login", body), d);
    expect(response.status).toBe(422);
    expect(d.backend.logIn).not.toHaveBeenCalled();
  });

  it("refuses a large request before reading it", async () => {
    const d = deps();
    const big = post("login", { email: "a@b.test", password: "pw" }, { "content-length": "5000" });
    expect((await logIn(big, d)).status).toBe(413);
  });

  it("refuses a login sent by another site", async () => {
    const d = deps();
    const request = post(
      "login",
      { email: "a@b.test", password: "pw" },
      { "sec-fetch-site": "cross-site" },
    );
    const response = await logIn(request, d);
    expect(response.status).toBe(403);
    expect(response.headers.getSetCookie()).toEqual([]);
    expect(d.backend.logIn).not.toHaveBeenCalled();
  });

  it("answers 502 when the backend cannot be reached", async () => {
    vi.spyOn(process.stderr, "write").mockReturnValue(true);
    const d = deps({
      logIn: async () => {
        throw new BackendUnavailable("down");
      },
    });
    const response = await logIn(post("login", { email: "a@b.test", password: "pw" }), d);
    expect(response.status).toBe(502);
  });
});

describe("logOut", () => {
  it("ends the login at the backend and removes the cookies", async () => {
    const d = deps();
    const response = await logOut(post("logout", "", { cookie: "kbbot_refresh=refresh-1" }), d);
    expect(response.status).toBe(204);
    expect(d.backend.logOut).toHaveBeenCalledWith("refresh-1");
    expect(response.headers.getSetCookie()).toEqual([
      "kbbot_access=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
      "kbbot_refresh=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
    ]);
  });

  it("removes the cookies even when the backend cannot be reached", async () => {
    const stderr = vi.spyOn(process.stderr, "write").mockReturnValue(true);
    const d = deps({
      logOut: async () => {
        throw new BackendUnavailable("down");
      },
    });
    const response = await logOut(post("logout", "", { cookie: "kbbot_refresh=refresh-1" }), d);
    expect(response.status).toBe(204);
    expect(response.headers.getSetCookie()).toHaveLength(2);
    expect(String(stderr.mock.calls[0]?.[0])).toContain("down");
  });

  it("without a login, only removes the cookies", async () => {
    const d = deps();
    expect((await logOut(post("logout", ""), d)).status).toBe(204);
    expect(d.backend.logOut).not.toHaveBeenCalled();
  });

  it("refuses a logout sent by another site", async () => {
    const d = deps();
    const request = post("logout", "", {
      cookie: "kbbot_refresh=refresh-1",
      "sec-fetch-site": "cross-site",
    });
    expect((await logOut(request, d)).status).toBe(403);
    expect(d.backend.logOut).not.toHaveBeenCalled();
  });
});

describe("refreshThenGo", () => {
  const url = "http://site.test/api/auth/refresh?next=%2Fchat%2Fc1";

  it("renews the login and goes back to the page", async () => {
    const d = deps();
    const response = await refreshThenGo(get(url, "kbbot_refresh=refresh-0"), d);
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/chat/c1");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.getSetCookie()).toHaveLength(2);
    expect(d.refresh).toHaveBeenCalledWith("refresh-0");
  });

  it("goes to the login page and ends the login when the token is refused", async () => {
    const d = deps(
      {},
      vi.fn(async () => null),
    );
    const response = await refreshThenGo(get(url, "kbbot_refresh=used"), d);
    expect(response.headers.get("location")).toBe("/login?next=%2Fchat%2Fc1");
    expect(response.headers.getSetCookie()).toEqual([
      "kbbot_access=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
      "kbbot_refresh=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
    ]);
  });

  it("goes to the login page without a refresh token", async () => {
    const d = deps();
    const response = await refreshThenGo(get(url), d);
    expect(response.headers.get("location")).toBe("/login?next=%2Fchat%2Fc1");
    expect(d.refresh).not.toHaveBeenCalled();
  });

  it("never sends the visitor to another site", async () => {
    const d = deps();
    const evil = "http://site.test/api/auth/refresh?next=%2F%2Fevil.test";
    const response = await refreshThenGo(get(evil, "kbbot_refresh=r"), d);
    expect(response.headers.get("location")).toBe("/chat");
  });

  it("says the backend is down instead of sending the visitor round in circles", async () => {
    vi.spyOn(process.stderr, "write").mockReturnValue(true);
    const d = deps(
      {},
      vi.fn(async () => {
        throw new BackendUnavailable("down");
      }),
    );
    const response = await refreshThenGo(get(url, "kbbot_refresh=r"), d);
    expect(response.status).toBe(502);
    expect(response.headers.has("location")).toBe(false);
    expect(response.headers.getSetCookie()).toEqual([]);
  });
});
