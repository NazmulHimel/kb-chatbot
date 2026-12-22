import "server-only";

import { env } from "@/lib/env";

import { type AuthBackend, createAuthBackend } from "./backend";
import type { AuthRouteDeps } from "./routes";
import { SharedRefresh } from "./shared-refresh";

/**
 * One backend client and one {@link SharedRefresh} for this server. Next.js bundles route
 * handlers and pages separately, so a module-level variable could exist more than once; the
 * global object exists once per process.
 */

const KEY = Symbol.for("kbbot.auth");

interface Auth {
  backend: AuthBackend;
  refresh: SharedRefresh;
}

function auth(): Auth {
  const store = globalThis as typeof globalThis & { [KEY]?: Auth };
  if (!store[KEY]) {
    const backend = createAuthBackend({ apiUrl: env().KBBOT_API_URL });
    store[KEY] = { backend, refresh: new SharedRefresh((token) => backend.refresh(token)) };
  }
  return store[KEY];
}

export function authBackend(): AuthBackend {
  return auth().backend;
}

export function authRouteDeps(): AuthRouteDeps {
  const { backend, refresh } = auth();
  return { backend, refresh: (token) => refresh.run(token) };
}
