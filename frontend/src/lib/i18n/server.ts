import "server-only";

import { cookies, headers } from "next/headers";

import { LANGUAGE_COOKIE, type Language, pickLanguage } from "./language";

/** The language of the current request, for server components. */
export async function getLanguage(): Promise<Language> {
  const [cookieStore, headerStore] = await Promise.all([cookies(), headers()]);
  return pickLanguage(cookieStore.get(LANGUAGE_COOKIE)?.value, headerStore.get("accept-language"));
}
