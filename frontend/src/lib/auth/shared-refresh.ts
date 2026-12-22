import type { Login } from "./backend";

/**
 * One refresh per refresh token, however many requests find the access token expired.
 *
 * The backend accepts each refresh token once, and a second use ends the whole login, because
 * it looks like a stolen copy. A page sends several calls at once, and all of them carry the
 * same cookies, so they must share one refresh. Requests that left the browser before it stored
 * the new cookies arrive a little later with the old token: they get the same result for
 * {@link KEEP_MS}. A failure to reach the backend is not kept, so the next call tries again.
 *
 * Kept in this server's memory, which is enough for one process (design decision 6).
 */

const KEEP_MS = 60_000;
const MAX_ENTRIES = 10_000;

interface Entry {
  result: Promise<Login | null>;
  /** When the result is forgotten; still running until then. */
  until: number;
}

export class SharedRefresh {
  private readonly entries = new Map<string, Entry>();

  constructor(
    private readonly refresh: (refreshToken: string) => Promise<Login | null>,
    private readonly now: () => number = Date.now,
  ) {}

  run(refreshToken: string): Promise<Login | null> {
    this.forgetOld();
    const known = this.entries.get(refreshToken);
    if (known) return known.result;

    const entry: Entry = { result: this.refresh(refreshToken), until: Infinity };
    this.entries.set(refreshToken, entry);
    entry.result.then(
      () => {
        entry.until = this.now() + KEEP_MS;
      },
      () => {
        if (this.entries.get(refreshToken) === entry) this.entries.delete(refreshToken);
      },
    );
    return entry.result;
  }

  /** How many tokens are remembered; for tests. */
  get size(): number {
    return this.entries.size;
  }

  private forgetOld(): void {
    const now = this.now();
    for (const [token, entry] of this.entries) {
      if (entry.until <= now) this.entries.delete(token);
    }
    // Oldest first (a Map keeps the order of arrival), and never one still running: a second
    // refresh with its token would end that login.
    for (const [token, entry] of this.entries) {
      if (this.entries.size < MAX_ENTRIES) break;
      if (entry.until !== Infinity) this.entries.delete(token);
    }
  }
}
