import "server-only";

import { z } from "zod";

import { forwardedFor } from "@/lib/client-address";
import { backendUnavailable, crossSiteRefused, problem } from "@/lib/responses";

import { type AuthBackend, BackendUnavailable, describe, type Login } from "./backend";
import { isCrossSite } from "./origin";
import { loginPath, safeNext } from "./paths";
import { endedSessionCookies, isSecure, readSession, sessionCookies } from "./session";

/**
 * The browser's side of logging in: `/api/auth/login`, `/logout` and `/refresh`. The backend
 * hands out tokens; these keep them in cookies and give the page only the user.
 */

export interface AuthRouteDeps {
  backend: AuthBackend;
  /** Shared, so that it never runs twice for one token (see `shared-refresh.ts`). */
  refresh: (refreshToken: string) => Promise<Login | null>;
  now?: () => Date;
}

const MAX_BODY_BYTES = 4096;
const credentials = z.object({
  email: z.string().min(1).max(254),
  password: z.string().min(1).max(128),
});
/** Headers of the backend's refusal that the login form needs. */
const PASSED_HEADERS = ["content-type", "retry-after", "x-request-id"];

/** `POST /api/auth/login` with `{email, password}`: sets the cookies, answers `{user}`. */
export async function logIn(request: Request, deps: AuthRouteDeps): Promise<Response> {
  if (isCrossSite(request)) return crossSiteRefused();
  const length = Number(request.headers.get("content-length") ?? 0);
  if (length > MAX_BODY_BYTES) return problem(413, "payload-too-large", "The request is too large");

  const parsed = credentials.safeParse(await request.json().catch(() => undefined));
  if (!parsed.success) {
    return problem(422, "validation-failed", "Send the e-mail address and password as JSON");
  }

  let result;
  try {
    const { email, password } = parsed.data;
    result = await deps.backend.logIn(email, password, forwardedFor(request.headers));
  } catch (error) {
    return unavailable(error);
  }
  if (!result.ok) {
    const headers = new Headers();
    for (const name of PASSED_HEADERS) {
      const value = result.response.headers.get(name);
      if (value !== null) headers.set(name, value);
    }
    return new Response(result.response.body, { status: result.response.status, headers });
  }

  const headers = new Headers();
  const now = deps.now?.() ?? new Date();
  for (const value of sessionCookies(result.login, { secure: isSecure(request), now })) {
    headers.append("set-cookie", value);
  }
  return Response.json({ user: result.login.user }, { headers });
}

/** `POST /api/auth/logout`: ends the login at the backend and removes the cookies. */
export async function logOut(request: Request, deps: AuthRouteDeps): Promise<Response> {
  if (isCrossSite(request)) return crossSiteRefused();
  const { refresh } = readSession(request.headers.get("cookie"));
  if (refresh) {
    try {
      await deps.backend.logOut(refresh);
    } catch (error) {
      // The cookies go anyway; the refresh token then ends when it expires.
      process.stderr.write(`Logging out at the backend failed: ${describe(error)}\n`);
    }
  }
  const headers = new Headers();
  for (const value of endedSessionCookies(isSecure(request))) headers.append("set-cookie", value);
  return new Response(null, { status: 204, headers });
}

/**
 * `GET /api/auth/refresh?next=/chat`: pages land here when their access cookie is gone but the
 * refresh cookie is still there, because a page cannot set cookies while it renders.
 */
export async function refreshThenGo(request: Request, deps: AuthRouteDeps): Promise<Response> {
  const next = safeNext(new URL(request.url).searchParams.get("next"));
  const secure = isSecure(request);
  const { refresh } = readSession(request.headers.get("cookie"));
  if (!refresh) return seeOther(loginPath(next));

  let login;
  try {
    login = await deps.refresh(refresh);
  } catch (error) {
    // Not to the login page: it would send the visitor back here, again and again.
    process.stderr.write(`Refreshing a login failed: ${describe(error)}\n`);
    return new Response("The API server cannot be reached. Please try again in a moment.", {
      status: 502,
      headers: { "content-type": "text/plain; charset=utf-8", "retry-after": "5" },
    });
  }
  if (!login) return seeOther(loginPath(next), endedSessionCookies(secure));
  const now = deps.now?.() ?? new Date();
  return seeOther(next, sessionCookies(login, { secure, now }));
}

function seeOther(location: string, cookies: string[] = []): Response {
  const headers = new Headers({ location, "cache-control": "no-store" });
  for (const value of cookies) headers.append("set-cookie", value);
  return new Response(null, { status: 303, headers });
}

function unavailable(error: unknown): Response {
  if (!(error instanceof BackendUnavailable)) throw error;
  process.stderr.write(`${error.message}\n`);
  return backendUnavailable();
}
