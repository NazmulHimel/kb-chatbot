import "server-only";

import { cookies } from "next/headers";
import createClient, { type Client } from "openapi-fetch";

import { describe } from "@/lib/auth/backend";
import { ACCESS_COOKIE } from "@/lib/auth/session";
import { env } from "@/lib/env";

import { unwrap } from "./client";
import type { paths } from "./schema";

const TIMEOUT_MS = 10_000;

/** Typed calls straight to the backend with the visitor's login, for server components. */
export async function serverApi(): Promise<Client<paths>> {
  const token = (await cookies()).get(ACCESS_COOKIE)?.value;
  return createClient<paths>({
    baseUrl: env().KBBOT_API_URL,
    headers: token ? { authorization: `Bearer ${token}` } : {},
    fetch: (request) =>
      globalThis.fetch(request, { cache: "no-store", signal: AbortSignal.timeout(TIMEOUT_MS) }),
  });
}

/**
 * The data a page starts with, or undefined if it cannot be loaded now: the page is shown
 * anyway, and its client components ask again and report what is wrong.
 */
export async function preload<T>(call: Parameters<typeof unwrap<T>>[0]): Promise<T | undefined> {
  try {
    return await unwrap(call);
  } catch (error) {
    process.stderr.write(`Loading a page's data failed: ${describe(error)}\n`);
    return undefined;
  }
}
