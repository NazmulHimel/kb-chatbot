import { z } from "zod";

import { WIDGET_TOKEN_HEADER } from "@/lib/api/identity";
import { apiError } from "@/lib/api/problem";

/**
 * The widget's visitor token: asked for with the widget key, the site the widget is on and the
 * visitor's random id, kept in memory only, and asked for again shortly before it expires.
 *
 * The backend gives one only for a key that is on and a site the key allows; the page that
 * embeds the widget cannot fake its site, because the browser shows the frame only on the
 * key's sites (`lib/widget-frame.ts`).
 */

/** Renewed this long before it expires, so a call never leaves with a token about to end. */
const RENEW_BEFORE_MS = 60_000;

const sessionSchema = z.object({
  access_token: z.string().min(1),
  expires_at: z.iso.datetime({ offset: true }),
  allow_shop_data: z.boolean(),
});

/** The key is unknown or turned off, or this site may not use it: asking again will not help. */
export class WidgetUnavailable extends Error {
  constructor() {
    super("This widget key cannot be used here");
    this.name = "WidgetUnavailable";
  }
}

interface Session {
  token: string;
  expiresAt: number;
  allowShopData: boolean;
}

export interface WidgetSession {
  /** A valid token; starts or renews the session when needed. */
  token(): Promise<string>;
  /** Whether the answers may use shop data; starts the session if needed. */
  allowsShopData(): Promise<boolean>;
  /** Forgets the token, after the backend refused it. */
  invalidate(): void;
}

export interface WidgetSessionOptions {
  key: string;
  /** The site the widget is shown on. */
  origin: string;
  visitorId: string;
  /** Looked up at each call when not given, so tests can replace it. */
  fetch?: typeof globalThis.fetch;
  now?: () => number;
}

export function createWidgetSession({
  key,
  origin,
  visitorId,
  fetch,
  now = Date.now,
}: WidgetSessionOptions): WidgetSession {
  let current: Promise<Session> | null = null;

  async function request(): Promise<Session> {
    const response = await (fetch ?? globalThis.fetch)("/api/v1/widget/sessions", {
      method: "POST",
      // Empty: no token yet, and no cookies of a login on this site either (`lib/proxy.ts`).
      headers: { "content-type": "application/json", [WIDGET_TOKEN_HEADER]: "" },
      body: JSON.stringify({ key, origin, visitor_id: visitorId }),
      cache: "no-store",
    });
    if ([403, 404, 422].includes(response.status)) {
      await response.body?.cancel();
      throw new WidgetUnavailable();
    }
    if (!response.ok) throw await apiError(response);
    const body = sessionSchema.parse(await response.json());
    return {
      token: body.access_token,
      expiresAt: Date.parse(body.expires_at),
      allowShopData: body.allow_shop_data,
    };
  }

  /** One request at a time; a failed one is forgotten, so the next call asks again. */
  function started(): Promise<Session> {
    const pending = request();
    current = pending;
    pending.catch(() => {
      if (current === pending) current = null;
    });
    return pending;
  }

  async function fresh(): Promise<Session> {
    const pending = current ?? started();
    const session = await pending;
    if (session.expiresAt - now() > RENEW_BEFORE_MS) return session;
    return current === pending ? started() : (current ?? started());
  }

  return {
    token: async () => (await fresh()).token,
    allowsShopData: async () => (await fresh()).allowShopData,
    invalidate() {
      current = null;
    },
  };
}
