import { describe, expect, it, vi } from "vitest";

import type { Login, SessionUser } from "./backend";
import { isCrossSite } from "./origin";
import { HOME, loginPath, refreshPath, safeNext } from "./paths";
import { endedSessionCookies, expiredAccessCookie, readSession, sessionCookies } from "./session";
import { sessionOf } from "./session-state";

const USER: SessionUser = { id: "u1", email: "ana@example.com", role: "admin", tenant_id: "demo" };
const LOGIN: Login = {
  accessToken: "a.b.c",
  accessExpiresAt: new Date("2026-12-22T10:15:00Z"),
  refreshToken: "r-1",
  refreshExpiresAt: new Date("2027-01-05T10:00:00Z"),
  user: USER,
};

describe("safeNext", () => {
  it.each([
    ["/chat", "/chat"],
    ["/chat/0190a5b2-7c3d", "/chat/0190a5b2-7c3d"],
    ["/admin?tab=sources", "/admin?tab=sources"],
    ["/chat/../admin", "/admin"],
  ])("keeps the page %s of this site", (value, expected) => {
    expect(safeNext(value)).toBe(expected);
  });

  it.each([
    [null],
    [undefined],
    [""],
    ["chat"],
    ["https://evil.test/chat"],
    ["//evil.test/chat"],
    ["/\\evil.test"],
    ["/\t/evil.test"],
    ["/login?next=/chat"],
    ["/api/auth/logout"],
    ["/api/v1/sources"],
  ])("goes to the chat instead of %j", (value) => {
    expect(safeNext(value)).toBe(HOME);
  });

  it("builds the login and refresh addresses with a safe next page", () => {
    expect(loginPath("/chat/c1?x=1")).toBe("/login?next=%2Fchat%2Fc1%3Fx%3D1");
    expect(loginPath("//evil.test")).toBe("/login?next=%2Fchat");
    expect(refreshPath("/admin")).toBe("/api/auth/refresh?next=%2Fadmin");
  });
});

describe("session cookies", () => {
  const now = new Date("2026-12-22T10:00:00Z");

  it("stores both tokens httpOnly; the access token goes 30 seconds early", () => {
    expect(sessionCookies(LOGIN, { secure: false, now })).toEqual([
      "kbbot_access=a.b.c; Path=/; Max-Age=870; HttpOnly; SameSite=Lax",
      "kbbot_refresh=r-1; Path=/; Max-Age=1209600; HttpOnly; SameSite=Lax",
    ]);
    for (const value of sessionCookies(LOGIN, { secure: true, now })) {
      expect(value).toMatch(/; Secure$/);
    }
  });

  it("never gives a negative age", () => {
    const late = new Date("2026-12-22T10:14:50Z");
    expect(sessionCookies(LOGIN, { secure: false, now: late })[0]).toContain("Max-Age=0;");
  });

  it("removes them", () => {
    expect(endedSessionCookies(false)).toEqual([
      "kbbot_access=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
      "kbbot_refresh=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
    ]);
    expect(expiredAccessCookie(true)).toBe(
      "kbbot_access=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure",
    );
  });

  it("reads them among other cookies; an empty one counts as missing", () => {
    expect(readSession("kbbot_language=bn; kbbot_access=a=b; kbbot_refresh=r")).toEqual({
      access: "a=b",
      refresh: "r",
    });
    expect(readSession("kbbot_access=; other=1")).toEqual({
      access: undefined,
      refresh: undefined,
    });
    expect(readSession(null)).toEqual({ access: undefined, refresh: undefined });
  });
});

describe("isCrossSite", () => {
  const request = (method: string, headers: Record<string, string> = {}) =>
    new Request("http://site.test/api/v1/chat", { method, headers });

  it("never refuses reading", () => {
    for (const method of ["GET", "HEAD", "OPTIONS"]) {
      expect(isCrossSite(request(method, { "sec-fetch-site": "cross-site" }))).toBe(false);
    }
  });

  it.each([
    [{ "sec-fetch-site": "same-origin" }, false],
    [{ "sec-fetch-site": "none" }, false],
    [{ "sec-fetch-site": "same-site" }, true],
    [{ "sec-fetch-site": "cross-site" }, true],
    // Sec-Fetch-Site decides when it is there.
    [{ "sec-fetch-site": "cross-site", origin: "http://site.test" }, true],
    [{ origin: "http://site.test", host: "site.test" }, false],
    [{ origin: "http://evil.test", host: "site.test" }, true],
    [{ origin: "http://site.test:8080", host: "site.test" }, true],
    [{ origin: "null", host: "site.test" }, true],
    [{}, false],
  ])("for a POST with %j: %s", (headers, refused) => {
    expect(isCrossSite(request("POST", headers))).toBe(refused);
  });
});

describe("sessionOf", () => {
  it("is the user the backend names for the access token", async () => {
    const me = vi.fn(async () => USER);
    expect(await sessionOf({ access: "a", refresh: "r" }, me)).toEqual({
      kind: "user",
      user: USER,
    });
    expect(me).toHaveBeenCalledWith("a");
  });

  it("renews the login when the access token is missing or refused", async () => {
    const refused = vi.fn(async () => null);
    expect(await sessionOf({ access: "a", refresh: "r" }, refused)).toEqual({ kind: "refresh" });
    const unused = vi.fn(async () => USER);
    expect(await sessionOf({ access: undefined, refresh: "r" }, unused)).toEqual({
      kind: "refresh",
    });
    expect(unused).not.toHaveBeenCalled();
  });

  it("asks for a login without a refresh token", async () => {
    expect(await sessionOf({ access: "a", refresh: undefined }, async () => null)).toEqual({
      kind: "login",
    });
    expect(await sessionOf({ access: undefined, refresh: undefined }, async () => USER)).toEqual({
      kind: "login",
    });
  });

  it("lets a backend that cannot be reached fail the page", async () => {
    const me = async () => {
      throw new Error("down");
    };
    await expect(sessionOf({ access: "a", refresh: "r" }, me)).rejects.toThrow("down");
  });
});
