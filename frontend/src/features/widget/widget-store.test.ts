import { describe, expect, it } from "vitest";

import { openWidgetStore } from "./widget-store";

const VISITOR = "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b";

/** `localStorage` as a map; `refuse` makes it throw like storage a browser blocks. */
function storage(initial: Record<string, string> = {}, refuse = false): Storage {
  const values = new Map(Object.entries(initial));
  const check = () => {
    if (refuse) throw new DOMException("Blocked", "SecurityError");
  };
  return {
    get length() {
      return values.size;
    },
    clear: () => values.clear(),
    key: (i) => [...values.keys()][i] ?? null,
    getItem: (key) => (check(), values.get(key) ?? null),
    setItem: (key, value) => (check(), void values.set(key, value)),
    removeItem: (key) => void values.delete(key),
  };
}

describe("openWidgetStore", () => {
  it("gives a new visitor an id and keeps it", () => {
    const saved = storage();
    const first = openWidgetStore(saved);
    expect(first.visitor).toMatch(/^[0-9a-f-]{36}$/);
    expect(first.conversation()).toBeNull();
    expect(openWidgetStore(saved).visitor).toBe(first.visitor);
  });

  it("remembers the conversation, and forgets it", () => {
    const saved = storage();
    openWidgetStore(saved).saveConversation("c1");
    const again = openWidgetStore(saved);
    expect(again.conversation()).toBe("c1");
    again.saveConversation(null);
    expect(openWidgetStore(saved).conversation()).toBeNull();
  });

  it.each([
    ["not JSON", "{"],
    ["no object", "42"],
    ["no visitor id", JSON.stringify({ conversation: "c1" })],
    ["a visitor id that is not one", JSON.stringify({ visitor: "admin", conversation: "c1" })],
  ])("starts afresh from %s", (_case, value) => {
    const store = openWidgetStore(storage({ kbbot_widget: value }));
    expect(store.visitor).toMatch(/^[0-9a-f-]{36}$/);
    expect(store.visitor).not.toBe("admin");
    expect(store.conversation()).toBeNull();
  });

  it("reads what it saved", () => {
    const value = JSON.stringify({ visitor: VISITOR, conversation: "c9" });
    const store = openWidgetStore(storage({ kbbot_widget: value }));
    expect([store.visitor, store.conversation()]).toEqual([VISITOR, "c9"]);
  });

  it.each([
    ["blocked", storage({}, true)],
    ["missing", null],
  ])("keeps everything in memory when storage is %s", (_case, blocked) => {
    const store = openWidgetStore(blocked);
    store.saveConversation("c1");
    expect(store.visitor).toMatch(/^[0-9a-f-]{36}$/);
    expect(store.conversation()).toBe("c1");
  });
});
