/**
 * Refuses changing requests that another site makes the browser send (CSRF).
 *
 * The login cookies already stay behind on other sites' forms (`SameSite=Lax`); this is the
 * second lock. Browsers say where a request comes from in `Sec-Fetch-Site`, older ones only in
 * `Origin`. A request with neither does not come from a browser page and carries no cookie
 * the browser added on its own. The same rules as Go's `http.CrossOriginProtection`.
 */

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

export function isCrossSite(request: Request): boolean {
  if (SAFE_METHODS.has(request.method)) return false;

  const fetchSite = request.headers.get("sec-fetch-site");
  if (fetchSite !== null) return fetchSite !== "same-origin" && fetchSite !== "none";

  const origin = request.headers.get("origin");
  if (origin === null) return false;
  const host = request.headers.get("host") ?? new URL(request.url).host;
  try {
    return new URL(origin).host !== host;
  } catch {
    // `Origin: null`, from sandboxed frames and some redirects.
    return true;
  }
}
