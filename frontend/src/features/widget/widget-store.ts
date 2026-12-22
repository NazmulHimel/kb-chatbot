/**
 * What the widget remembers between visits: its visitor id and the conversation it showed.
 *
 * Kept in the iframe's own `localStorage`, which browsers keep apart for each site the widget
 * is embedded in. Where storage is blocked, it lives in memory and ends with the page.
 */

const KEY = "kbbot_widget";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

interface Saved {
  visitor: string;
  conversation: string | null;
}

export interface WidgetStore {
  readonly visitor: string;
  conversation(): string | null;
  saveConversation(id: string | null): void;
}

/** `localStorage` if this page may use it, else null. */
export function browserStorage(): Storage | null {
  try {
    const storage = window.localStorage;
    storage.getItem(KEY); // blocked storage throws here, not on access in every browser
    return storage;
  } catch {
    return null;
  }
}

export function openWidgetStore(storage: Storage | null = browserStorage()): WidgetStore {
  const saved = read(storage);
  const state: Saved = saved ?? { visitor: crypto.randomUUID(), conversation: null };
  if (!saved) write(storage, state);
  return {
    visitor: state.visitor,
    conversation: () => state.conversation,
    saveConversation(id) {
      state.conversation = id;
      write(storage, state);
    },
  };
}

function read(storage: Storage | null): Saved | null {
  try {
    const value: unknown = JSON.parse(storage?.getItem(KEY) ?? "null");
    if (typeof value !== "object" || value === null) return null;
    const { visitor, conversation } = value as Record<string, unknown>;
    if (typeof visitor !== "string" || !UUID.test(visitor)) return null;
    return { visitor, conversation: typeof conversation === "string" ? conversation : null };
  } catch {
    return null; // not JSON, or storage refused
  }
}

function write(storage: Storage | null, state: Saved): void {
  try {
    storage?.setItem(KEY, JSON.stringify(state));
  } catch {
    // Full or refused: the state stays in memory for this visit.
  }
}
