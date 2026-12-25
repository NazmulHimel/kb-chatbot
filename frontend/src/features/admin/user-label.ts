import type { Dictionary } from "@/lib/i18n/dictionary";

const VISITOR = "visitor:";

/** Who asked. The end of an id tells people apart; the start may only be the time it was made. */
export function userLabel(
  userId: string | null,
  texts: Pick<Dictionary["admin"]["conversations"], "user" | "visitor" | "nobody">,
): string {
  if (userId === null) return texts.nobody;
  const end = userId.slice(-8);
  return userId.startsWith(VISITOR) ? texts.visitor(end) : texts.user(end);
}
