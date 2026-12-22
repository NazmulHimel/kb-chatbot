/**
 * Messages between the widget and the page that embeds it (`public/embed.js`). Each side
 * accepts a message only from the other's window and origin; the messages carry no data.
 */

export const READY = "kbbot:ready"; // widget → page: it listens now
export const OPENED = "kbbot:opened"; // page → widget: the frame was opened
export const CLOSE = "kbbot:close"; // widget → page: close the frame

/** The origin of the embedding page, from the widget's address; null if it is not one. */
export function parentOrigin(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    // Other schemes (javascript:, data:, file:) have the origin "null", so they fail here too.
    return new URL(value).origin === value ? value : null;
  } catch {
    return null;
  }
}

export function isMessage(data: unknown, type: string): boolean {
  return typeof data === "object" && data !== null && (data as { type?: unknown }).type === type;
}
