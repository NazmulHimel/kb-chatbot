import type { SessionUser } from "./backend";
import type { SessionTokens } from "./session";

/** What a page knows about its visitor before it renders. */
export type Session =
  | { kind: "user"; user: SessionUser }
  /** No valid access token, but a refresh token: renew it, then come back. */
  | { kind: "refresh" }
  | { kind: "login" };

/**
 * Asks the backend who the access token belongs to, so a deactivated user or a token the
 * backend no longer accepts is noticed. Throws if the backend cannot be reached.
 */
export async function sessionOf(
  tokens: SessionTokens,
  me: (accessToken: string) => Promise<SessionUser | null>,
): Promise<Session> {
  if (tokens.access) {
    const user = await me(tokens.access);
    if (user) return { kind: "user", user };
  }
  return tokens.refresh ? { kind: "refresh" } : { kind: "login" };
}
