import "server-only";

import { z } from "zod";

import type { components } from "@/lib/api/schema";

/**
 * The backend's login endpoints, called only by this server. Tokens never reach the browser:
 * they live in `httpOnly` cookies (see `session.ts`) and the forwarding route adds them.
 */

type Schemas = components["schemas"];
export type SessionUser = Schemas["UserOut"];

/** A login or refresh as the backend issued it. */
export interface Login {
  accessToken: string;
  accessExpiresAt: Date;
  refreshToken: string;
  refreshExpiresAt: Date;
  user: SessionUser;
}

const user = z.object({
  id: z.string(),
  email: z.string(),
  role: z.enum(["admin", "user"]),
  tenant_id: z.string(),
});
const loginOut = z.object({
  access_token: z.string().min(1),
  expires_at: z.iso.datetime({ offset: true }),
  refresh_token: z.string().min(1),
  refresh_expires_at: z.iso.datetime({ offset: true }),
  user,
});

// Fails to compile when the backend's user changes: run `npm run types:api`, then adapt.
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
const sameAsBackend: Same<z.infer<typeof user>, SessionUser> = true;
void sameAsBackend;

/** The backend could not be reached, or failed: nothing can be said about the login. */
export class BackendUnavailable extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "BackendUnavailable";
  }
}

export type LoginResult = { ok: true; login: Login } | { ok: false; response: Response };

export interface AuthBackend {
  /** A refusal (wrong login, too many tries, ...) comes back as the backend's response. */
  /** `clientAddress`: the visitor's X-Forwarded-For, for the per-address login limit. */
  logIn(email: string, password: string, clientAddress?: string | null): Promise<LoginResult>;
  /** A new pair, or null if the backend refuses the token. The token is used up either way. */
  refresh(refreshToken: string): Promise<Login | null>;
  /** Ends the login the token belongs to. */
  logOut(refreshToken: string): Promise<void>;
  /** The user of an access token, or null if the backend refuses it. */
  me(accessToken: string): Promise<SessionUser | null>;
}

export interface AuthBackendOptions {
  /** The backend, without a slash at the end. */
  apiUrl: string;
  fetch?: typeof globalThis.fetch;
  timeoutMs?: number;
}

export function createAuthBackend({
  apiUrl,
  fetch = globalThis.fetch,
  timeoutMs = 10_000,
}: AuthBackendOptions): AuthBackend {
  async function call(path: string, init: RequestInit): Promise<Response> {
    let response: Response;
    try {
      response = await fetch(`${apiUrl}/api/v1/auth/${path}`, {
        ...init,
        cache: "no-store",
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (error) {
      throw new BackendUnavailable(`The API server cannot be reached (${describe(error)})`, {
        cause: error,
      });
    }
    if (response.status >= 500) {
      await response.body?.cancel();
      throw new BackendUnavailable(`The API server answered ${response.status}`);
    }
    return response;
  }

  const post = (path: string, body: unknown, extra: Record<string, string> = {}) =>
    call(path, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json", ...extra },
      body: JSON.stringify(body),
    });

  async function readLogin(response: Response): Promise<Login> {
    const parsed = loginOut.safeParse(await response.json().catch(() => undefined));
    if (!parsed.success) throw new BackendUnavailable("The API server sent an unexpected login");
    const data = parsed.data;
    return {
      accessToken: data.access_token,
      accessExpiresAt: new Date(data.expires_at),
      refreshToken: data.refresh_token,
      refreshExpiresAt: new Date(data.refresh_expires_at),
      user: data.user,
    };
  }

  return {
    async logIn(email, password, clientAddress) {
      const extra = clientAddress ? { "x-forwarded-for": clientAddress } : undefined;
      const response = await post("login", { email, password }, extra);
      if (!response.ok) return { ok: false, response };
      return { ok: true, login: await readLogin(response) };
    },

    async refresh(refreshToken) {
      const response = await post("refresh", { refresh_token: refreshToken });
      if (response.ok) return readLogin(response);
      await response.body?.cancel();
      if (response.status === 401 || response.status === 422) return null;
      throw new BackendUnavailable(`The API server answered ${response.status} to a refresh`);
    },

    async logOut(refreshToken) {
      const response = await post("logout", { refresh_token: refreshToken });
      await response.body?.cancel();
    },

    async me(accessToken) {
      const response = await call("me", {
        headers: { accept: "application/json", authorization: `Bearer ${accessToken}` },
      });
      if (response.status === 401) {
        await response.body?.cancel();
        return null;
      }
      const parsed = user.safeParse(await response.json().catch(() => undefined));
      if (!response.ok || !parsed.success) {
        throw new BackendUnavailable(`The API server answered ${response.status} to /auth/me`);
      }
      return parsed.data;
    },
  };
}

export function describe(error: unknown): string {
  if (!(error instanceof Error)) return String(error);
  return error.cause instanceof Error ? `${error.message} (${error.cause.message})` : error.message;
}
