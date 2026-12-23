import "server-only";

import { z } from "zod";

import { describe } from "./auth/backend";
import { NO_FRAMING } from "./frame-policy";

/**
 * Which sites may show the widget in a frame: the sites of its widget key, sent to the browser
 * as `Content-Security-Policy: frame-ancestors ...` with the widget page (`src/proxy.ts`).
 *
 * This is what keeps other websites from embedding the chat with a key they copied: the
 * browser refuses to show the frame on any other site. Anything unclear (no key, an unknown
 * or turned-off key, a backend that cannot be reached) gives `'none'`: no site may frame it.
 */

export { NO_FRAMING };

/** As the backend checks it; anything else is not asked about. */
const PUBLIC_KEY = /^wk_[A-Za-z0-9_-]{16,64}$/;
/**
 * A scheme, host and port, as the backend stores them. Checked again here: a space, `;` or
 * `,` would add sources or directives to the policy.
 */
const ORIGIN = /^https?:\/\/(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?$/;
const keySchema = z.object({ allowed_origins: z.array(z.string().regex(ORIGIN)).max(20) });

export interface FrameOptions {
  /** The backend, without a slash at the end. */
  apiUrl: string;
  fetch?: typeof globalThis.fetch;
  timeoutMs?: number;
}

export function isPublicKey(value: unknown): value is string {
  return typeof value === "string" && PUBLIC_KEY.test(value);
}

/** The `Content-Security-Policy` value for the widget page with this key. */
export async function frameAncestors(
  key: string | null,
  { apiUrl, fetch = globalThis.fetch, timeoutMs = 3000 }: FrameOptions,
): Promise<string> {
  if (!isPublicKey(key)) return NO_FRAMING;
  let response: Response;
  try {
    response = await fetch(`${apiUrl}/api/v1/widget/keys/${encodeURIComponent(key)}`, {
      headers: { accept: "application/json" },
      signal: AbortSignal.timeout(timeoutMs),
      cache: "no-store",
    });
  } catch (error) {
    process.stderr.write(`Looking up a widget key failed: ${describe(error)}\n`);
    return NO_FRAMING;
  }
  if (!response.ok) {
    await response.body?.cancel();
    if (response.status !== 404) {
      process.stderr.write(`Looking up a widget key failed: HTTP ${response.status}\n`);
    }
    return NO_FRAMING;
  }
  const parsed = keySchema.safeParse(await response.json().catch(() => null));
  if (!parsed.success || parsed.data.allowed_origins.length === 0) {
    process.stderr.write("Looking up a widget key failed: not the answer the backend promises\n");
    return NO_FRAMING;
  }
  return `frame-ancestors ${parsed.data.allowed_origins.join(" ")}`;
}
