/**
 * The visitor's address for the backend's per-address limits (logins, widget sessions).
 *
 * The backend sees only this server's address, so the forwarding passes on `X-Forwarded-For`
 * as this server received it. Next keeps a value the browser sent itself, so the address can
 * only be trusted behind a reverse proxy that replaces the header (see docs/plans/phase-03.md,
 * 13.5). Anything that is not a list of addresses is dropped.
 */
const ADDRESSES = /^[0-9A-Fa-f.:[\]]+(?:\s*,\s*[0-9A-Fa-f.:[\]]+)*$/;
const MAX_CHARS = 512;

export const FORWARDED_FOR = "x-forwarded-for";

export function forwardedFor(headers: Headers): string | null {
  const value = headers.get(FORWARDED_FOR)?.trim();
  if (!value || value.length > MAX_CHARS || !ADDRESSES.test(value)) return null;
  return value;
}
