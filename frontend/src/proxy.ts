import { type NextRequest, NextResponse } from "next/server";

import { env } from "@/lib/env";
import { NO_FRAMING } from "@/lib/frame-policy";
import { contentSecurityPolicy, newNonce } from "@/lib/security-headers";
import { frameAncestors } from "@/lib/widget-frame";

const WIDGET_PAGE = "/widget";

/**
 * Runs before every page: a Content-Security-Policy with a new nonce (`lib/security-headers.ts`)
 * and who may show the page in a frame. Nobody may, except the widget page on the sites of its
 * widget key (`lib/widget-frame.ts`). A page cannot set its own response headers, so this is
 * done here; Next reads the nonce from the request's copy of the policy.
 */
export async function proxy(request: NextRequest) {
  const widget = request.nextUrl.pathname === WIDGET_PAGE;
  const ancestors = widget
    ? await frameAncestors(request.nextUrl.searchParams.get("key"), {
        apiUrl: env().KBBOT_API_URL,
      })
    : NO_FRAMING;
  const policy = contentSecurityPolicy({
    nonce: newNonce(),
    frameAncestors: ancestors,
    development: process.env.NODE_ENV === "development",
  });

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("content-security-policy", policy);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("content-security-policy", policy);
  // For browsers without frame-ancestors; the widget's sites are named by the policy alone.
  if (!widget) response.headers.set("x-frame-options", "DENY");
  return response;
}

export const config = {
  matcher: [
    {
      // Not the API routes, Next's own files, or the files in public/ (embed.js runs on shop
      // sites, the demo page is a plain file).
      source: "/((?!api/|_next/static|_next/image|favicon.ico|embed.js|widget-demo.html).*)",
      // Prefetches from next/link are data, not pages.
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
