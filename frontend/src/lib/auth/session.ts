import type { Login } from "./backend";

/**
 * The login lives in two `httpOnly` cookies that page scripts cannot read. `SameSite=Lax`
 * keeps them out of other sites' forms and frames; changing requests also check their origin
 * (`origin.ts`).
 *
 * The access cookie expires a little before its token, so the browser drops it before the
 * backend would refuse it: a request without one is refreshed first.
 */

export const ACCESS_COOKIE = "kbbot_access";
export const REFRESH_COOKIE = "kbbot_refresh";
const EARLY_SECONDS = 30;

export interface SessionTokens {
  access: string | undefined;
  refresh: string | undefined;
}

export function readSession(cookieHeader: string | null): SessionTokens {
  return {
    access: readCookie(cookieHeader, ACCESS_COOKIE),
    refresh: readCookie(cookieHeader, REFRESH_COOKIE),
  };
}

/** `Set-Cookie` values that store a login. */
export function sessionCookies(login: Login, { secure, now }: { secure: boolean; now: Date }) {
  const secondsUntil = (time: Date) => Math.floor((time.getTime() - now.getTime()) / 1000);
  return [
    cookie(
      ACCESS_COOKIE,
      login.accessToken,
      secondsUntil(login.accessExpiresAt) - EARLY_SECONDS,
      secure,
    ),
    cookie(REFRESH_COOKIE, login.refreshToken, secondsUntil(login.refreshExpiresAt), secure),
  ];
}

/** `Set-Cookie` values that remove the login. */
export function endedSessionCookies(secure: boolean): string[] {
  return [cookie(ACCESS_COOKIE, "", 0, secure), cookie(REFRESH_COOKIE, "", 0, secure)];
}

/** Removes only the access token: the next request then refreshes the login. */
export function expiredAccessCookie(secure: boolean): string {
  return cookie(ACCESS_COOKIE, "", 0, secure);
}

/** Cookies over https only, when the site is served over https. */
export function isSecure(request: Request): boolean {
  return new URL(request.url).protocol === "https:";
}

function cookie(name: string, value: string, maxAge: number, secure: boolean): string {
  const attributes = [`Path=/`, `Max-Age=${Math.max(maxAge, 0)}`, "HttpOnly", "SameSite=Lax"];
  if (secure) attributes.push("Secure");
  return [`${name}=${value}`, ...attributes].join("; ");
}

function readCookie(header: string | null, name: string): string | undefined {
  for (const part of header?.split(";") ?? []) {
    const [key, ...value] = part.trim().split("=");
    if (key === name) return value.join("=") || undefined;
  }
  return undefined;
}
