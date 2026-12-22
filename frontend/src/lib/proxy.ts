import "server-only";

import { describe, type Login } from "./auth/backend";
import { isCrossSite } from "./auth/origin";
import {
  endedSessionCookies,
  expiredAccessCookie,
  isSecure,
  readSession,
  sessionCookies,
} from "./auth/session";
import { backendUnavailable, crossSiteRefused, problem } from "./responses";

/**
 * Forwards the browser's `/api/v1/...` calls to the FastAPI backend.
 *
 * The browser only talks to this site: no CORS, and the backend's address stays on the server.
 * This is the one place that says who is asking: the access token from the login cookie, as
 * `Authorization`. Without one, the refresh cookie is swapped for a new pair first; the
 * backend refuses the call if there is no login. Identity headers the browser sends are
 * dropped, and changing requests from other sites are refused (CSRF). Bodies pass through as
 * streams in both directions, so uploads are not held in memory and an answer reaches the
 * browser piece by piece.
 */

/** Everything else stays here: cookies, `Authorization`, `X-Tenant-ID`, `X-User-ID`, ... */
const REQUEST_HEADERS = ["accept", "content-type", "x-request-id"];
const RESPONSE_HEADERS = [
  "cache-control",
  "content-disposition",
  "content-type",
  "retry-after",
  "x-accel-buffering",
  "x-request-id",
];
/** They answer with tokens, which must not reach page scripts: `/api/auth/*` is the way in. */
const TOKEN_ENDPOINTS = new Set(["login", "refresh", "logout"]);

export interface ForwardOptions {
  /** The backend, without a slash at the end. */
  apiUrl: string;
  /** Swaps a refresh token for a new pair; shared between requests (`auth/shared-refresh.ts`). */
  refresh: (refreshToken: string) => Promise<Login | null>;
  fetch?: typeof globalThis.fetch;
  now?: () => Date;
}

/** Forwards `request` to `/api/v1/<path>` of the backend and passes its answer back. */
export async function forward(
  request: Request,
  path: readonly string[],
  { apiUrl, refresh, fetch = globalThis.fetch, now = () => new Date() }: ForwardOptions,
): Promise<Response> {
  // `..` would leave /api/v1 once the address is resolved. Next.js has decoded the segments.
  if (path.some((segment) => segment === "." || segment === "..")) {
    return problem(404, "not-found", "No such endpoint");
  }
  if (path[0] === "auth" && TOKEN_ENDPOINTS.has(path[1] ?? "")) {
    return problem(404, "not-found", "No such endpoint");
  }
  if (isCrossSite(request)) return crossSiteRefused();

  const incoming = new URL(request.url);
  const target = `${apiUrl}/api/v1/${path.map(encodeURIComponent).join("/")}${incoming.search}`;
  const secure = isSecure(request);
  const session = readSession(request.headers.get("cookie"));

  let token = session.access;
  const cookies: string[] = [];
  if (!token && session.refresh) {
    let login: Login | null;
    try {
      login = await refresh(session.refresh);
    } catch (error) {
      process.stderr.write(`Refreshing a login failed: ${describe(error)}\n`);
      return backendUnavailable();
    }
    if (login) {
      token = login.accessToken;
      cookies.push(...sessionCookies(login, { secure, now: now() }));
    } else {
      cookies.push(...endedSessionCookies(secure));
    }
  }

  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  if (token) headers.set("authorization", `Bearer ${token}`);

  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? request.body : null,
      // Needed to send a stream; Node's fetch knows it, the DOM types do not yet.
      ...({ duplex: "half" } as RequestInit),
      // Leaving cancels the backend call, which stops the language model.
      signal: request.signal,
      cache: "no-store",
    });
  } catch (error) {
    if (request.signal.aborted) return new Response(null, { status: 499 });
    process.stderr.write(`Forwarding to ${target} failed: ${describe(error)}\n`);
    return backendUnavailable();
  }

  // The backend refused the token from the cookie (it was restarted with a new secret, or the
  // user was deactivated): drop it, so the next request renews the login, or ends it.
  if (upstream.status === 401 && session.access !== undefined && token === session.access) {
    cookies.push(expiredAccessCookie(secure));
  }

  const responseHeaders = new Headers();
  for (const name of RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value !== null) responseHeaders.set(name, value);
  }
  for (const value of cookies) responseHeaders.append("set-cookie", value);
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}
