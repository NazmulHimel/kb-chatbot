import type { paths } from "@/lib/api/schema";

/**
 * What the list of conversations is limited to. It lives in the page's address, so that Back, a
 * reload and a link show the same list. Used by server and client components.
 */

type Query = NonNullable<paths["/api/v1/admin/conversations"]["get"]["parameters"]["query"]>;

export const ROUTES = ["rag", "sql", "hybrid", "chitchat"] as const;
export const OUTCOMES = ["answered", "unknown", "refused", "stopped", "failed"] as const;
export const RATINGS = ["up", "down"] as const;
export const PERIODS = [1, 7, 30, 90] as const;
/** The longest search text the backend takes. */
export const MAX_SEARCH_LENGTH = 200;

const DAY_MS = 24 * 60 * 60_000;

/** What is undefined does not matter. */
export interface ConversationFilter {
  q?: string;
  route?: (typeof ROUTES)[number];
  outcome?: (typeof OUTCOMES)[number];
  rating?: (typeof RATINGS)[number];
  days?: (typeof PERIODS)[number];
}

/** The filter in an address; anything in it that is not a filter is ignored. */
export function readFilter(params: URLSearchParams): ConversationFilter {
  const one = <T extends string | number>(name: string, allowed: readonly T[]) =>
    allowed.find((value) => String(value) === params.get(name));
  return {
    q: params.get("q")?.trim().slice(0, MAX_SEARCH_LENGTH) || undefined,
    route: one("route", ROUTES),
    outcome: one("outcome", OUTCOMES),
    rating: one("rating", RATINGS),
    days: one("days", PERIODS),
  };
}

/** The filter as the end of an address: `?q=refund&route=rag`, or nothing. */
export function writeFilter({ q, route, outcome, rating, days }: ConversationFilter): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries({ q, route, outcome, rating, days })) {
    if (value !== undefined) params.set(name, String(value));
  }
  return params.size > 0 ? `?${params}` : "";
}

/** The filter as the backend wants it; a period ends now. */
export function filterQuery({ days, ...rest }: ConversationFilter, now = Date.now()): Query {
  return {
    ...rest,
    since: days === undefined ? undefined : new Date(now - days * DAY_MS).toISOString(),
  };
}
