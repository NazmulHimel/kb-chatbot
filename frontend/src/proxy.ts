import { type NextRequest, NextResponse } from "next/server";

import { env } from "@/lib/env";
import { frameAncestors } from "@/lib/widget-frame";

/**
 * Runs before the widget page: says which sites may show it in a frame (`lib/widget-frame.ts`).
 * A page cannot set its own response headers, so this is done here.
 */
export async function proxy(request: NextRequest) {
  const policy = await frameAncestors(request.nextUrl.searchParams.get("key"), {
    apiUrl: env().KBBOT_API_URL,
  });
  const response = NextResponse.next();
  response.headers.set("content-security-policy", policy);
  return response;
}

export const config = { matcher: "/widget" };
