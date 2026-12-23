import "server-only";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { cache } from "react";

import type { SessionUser } from "./backend";
import { loginPath, refreshPath } from "./paths";
import { authBackend } from "./server";
import { ACCESS_COOKIE, REFRESH_COOKIE } from "./session";
import { type Session, sessionOf } from "./session-state";

/** The visitor of this request; asked once, however many layouts and pages want it. */
export const currentSession = cache(async (): Promise<Session> => {
  const store = await cookies();
  const tokens = {
    access: store.get(ACCESS_COOKIE)?.value || undefined,
    refresh: store.get(REFRESH_COOKIE)?.value || undefined,
  };
  return sessionOf(tokens, (token) => authBackend().me(token));
});

/**
 * The logged-in user. Otherwise the visitor goes to renew the login or to the login page, and
 * comes back to `path` afterwards. Roles are checked by the page; the backend checks them too.
 */
export async function requireUser(path: string): Promise<SessionUser> {
  const session = await currentSession();
  if (session.kind === "refresh") redirect(refreshPath(path));
  if (session.kind === "login") redirect(loginPath(path));
  return session.user;
}

/** As {@link requireUser}, but null for a user who is not an admin. */
export async function requireAdmin(path: string): Promise<SessionUser | null> {
  const user = await requireUser(path);
  return user.role === "admin" ? user : null;
}
