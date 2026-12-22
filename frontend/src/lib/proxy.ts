import "server-only";

import { WIDGET_VISITOR_HEADER } from "./api/identity";

/**
 * Forwards the browser's `/api/v1/...` calls to the FastAPI backend.
 *
 * The browser only talks to this site: no CORS, and the backend's address stays on the server.
 * This is the one place that says who is asking. Until login (step 13.3) that is the tenant
 * from the settings and a random visitor id kept in an `httpOnly` cookie; identity headers the
 * browser sends are dropped. The widget, whose iframe gets no cookies on other sites, sends
 * the id it keeps in its own storage instead (see `api/identity.ts`). Bodies pass through as streams in both directions, so uploads are
 * not held in memory and an answer reaches the browser piece by piece.
 */

export const VISITOR_COOKIE = "kbbot_visitor";
const VISITOR_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const ONE_YEAR = 365 * 24 * 60 * 60;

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

export interface ForwardOptions {
  /** The backend, without a slash at the end. */
  apiUrl: string;
  tenant: string;
  fetch?: typeof globalThis.fetch;
}

/** Forwards `request` to `/api/v1/<path>` of the backend and passes its answer back. */
export async function forward(
  request: Request,
  path: readonly string[],
  { apiUrl, tenant, fetch = globalThis.fetch }: ForwardOptions,
): Promise<Response> {
  // `..` would leave /api/v1 once the address is resolved. Next.js has decoded the segments.
  if (path.some((segment) => segment === "." || segment === "..")) {
    return problem(404, "not-found", "No such endpoint");
  }
  const incoming = new URL(request.url);
  const target = `${apiUrl}/api/v1/${path.map(encodeURIComponent).join("/")}${incoming.search}`;

  const widgetVisitor = request.headers.get(WIDGET_VISITOR_HEADER);
  const widget = widgetVisitor !== null && VISITOR_ID.test(widgetVisitor);
  const visitor = widget
    ? widgetVisitor
    : readCookie(request.headers.get("cookie"), VISITOR_COOKIE);
  const visitorId = visitor && VISITOR_ID.test(visitor) ? visitor : crypto.randomUUID();

  const headers = new Headers({ "x-tenant-id": tenant, "x-user-id": visitorId });
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }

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
    return problem(502, "backend-unavailable", "The API server cannot be reached");
  }

  const responseHeaders = new Headers();
  for (const name of RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value !== null) responseHeaders.set(name, value);
  }
  // Never for the widget: its id is valid, so it is kept as it is.
  if (visitorId !== visitor) {
    responseHeaders.append("set-cookie", visitorCookie(visitorId, incoming.protocol === "https:"));
  }
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}

function readCookie(header: string | null, name: string): string | undefined {
  for (const part of header?.split(";") ?? []) {
    const [key, ...value] = part.trim().split("=");
    if (key === name) return value.join("=");
  }
  return undefined;
}

function visitorCookie(id: string, secure: boolean): string {
  const attributes = [`Path=/`, `Max-Age=${ONE_YEAR}`, "HttpOnly", "SameSite=Lax"];
  if (secure) attributes.push("Secure");
  return [`${VISITOR_COOKIE}=${id}`, ...attributes].join("; ");
}

function problem(status: number, code: string, detail: string): Response {
  return Response.json(
    { type: `urn:kbbot:problem:${code}`, status, detail },
    { status, headers: { "content-type": "application/problem+json" } },
  );
}

function describe(error: unknown): string {
  if (!(error instanceof Error)) return String(error);
  return error.cause instanceof Error ? `${error.message} (${error.cause.message})` : error.message;
}
