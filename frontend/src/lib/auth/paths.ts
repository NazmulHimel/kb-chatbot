import type { Route } from "next";

/**
 * Where to go after logging in. The address comes from the browser (`?next=`), so only a page
 * of this site is accepted; anything else would send the visitor to another site. The results
 * are typed as routes of this site, which they are once checked.
 */

export const HOME: Route = "/chat";
const BASE = "http://site.invalid";

export function safeNext(value: string | null | undefined): Route {
  if (!value?.startsWith("/")) return HOME;
  let url: URL;
  try {
    url = new URL(value, BASE);
  } catch {
    return HOME;
  }
  // `//other.site`, `/\other.site` and tabs or new lines in between all end up here.
  if (url.origin !== BASE) return HOME;
  if (url.pathname === "/login" || url.pathname.startsWith("/api/")) return HOME;
  return `${url.pathname}${url.search}` as Route;
}

export function loginPath(next: string): Route {
  return `/login?next=${encodeURIComponent(safeNext(next))}` as Route;
}

/** Renews the login with the refresh cookie, then goes on to `next`. */
export function refreshPath(next: string): Route {
  return `/api/auth/refresh?next=${encodeURIComponent(safeNext(next))}` as Route;
}
