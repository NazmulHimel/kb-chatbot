import { NO_FRAMING } from "./frame-policy";

/**
 * The Content-Security-Policy of every page, set per request by `src/proxy.ts` (Next's guide
 * "Content Security Policy"). Scripts run only from this site and only with the nonce of the
 * request, which Next puts on its own scripts; `'strict-dynamic'` lets those load the rest.
 *
 * Styles allow `'unsafe-inline'`: components set inline styles, and a style nonce would make
 * browsers ignore it. Pages talk only to this server (`connect-src 'self'`); the backend is
 * reached through `/api/*`.
 */
export interface PolicyOptions {
  nonce: string;
  /** A `frame-ancestors` directive: who may show the page in a frame. */
  frameAncestors?: string;
  /** React needs `eval` in development for its error stacks; never in production. */
  development?: boolean;
}

export function contentSecurityPolicy({
  nonce,
  frameAncestors = NO_FRAMING,
  development = false,
}: PolicyOptions): string {
  const scripts = ["'self'", `'nonce-${nonce}'`, "'strict-dynamic'"];
  if (development) scripts.push("'unsafe-eval'");
  return [
    "default-src 'self'",
    `script-src ${scripts.join(" ")}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' blob: data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    frameAncestors,
  ].join("; ");
}

/** 16 random bytes in base64: new for every page view, so a script cannot guess it. */
export function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

/** Headers for every answer of this server, pages and files alike (`next.config.ts`). */
export const STATIC_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()",
  },
];
