// Tests public/embed.js, the plain script other sites load. A .tsx test, to run in a simulated browser.
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

// Tests run from frontend/.
const code = readFileSync(join(process.cwd(), "public", "embed.js"), "utf8");
const APP = "http://app.test";
const KEY = "wk_0123456789abcdefghij";

/** Adds the script tag as a site would, and runs the script. */
function embed(lang?: string, key: string | null = KEY) {
  const script = document.createElement("script");
  script.src = `${APP}/embed.js`;
  if (key !== null) script.dataset.key = key;
  if (lang) script.dataset.lang = lang;
  document.body.append(script);
  new Function(code)();
  const host = document.querySelector("kbbot-chat") as HTMLElement;
  const root = host.shadowRoot!;
  return {
    host,
    bubble: root.querySelector("button")!,
    frame: root.querySelector<HTMLElement>(".frame")!,
    iframe: () => root.querySelector("iframe"),
  };
}

function message(type: string, source: MessageEventSource | null, origin = APP) {
  window.dispatchEvent(new MessageEvent("message", { data: { type }, source, origin }));
}

afterEach(() => {
  document.body.innerHTML = "";
  delete (window as { __kbbotWidget?: boolean }).__kbbotWidget;
});

describe("embed.js", () => {
  it("adds a closed chat button, apart from the page and its styles", () => {
    const styles = document.styleSheets.length;
    const { host, bubble, frame, iframe } = embed();

    expect(bubble).toHaveAttribute("aria-label", "Open the chat");
    expect(bubble).toHaveAttribute("aria-expanded", "false");
    expect(frame.hidden).toBe(true);
    expect(iframe()).toBeNull(); // nothing is loaded before the visitor asks for it
    expect(host.style.getPropertyValue("position")).toBe("fixed");
    expect(host.style.getPropertyPriority("position")).toBe("important");
    expect(document.styleSheets.length).toBe(styles); // its styles are in the shadow root
  });

  it("opens the chat from this script's site, telling it which page embeds it", () => {
    const { bubble, frame, iframe } = embed();

    bubble.click();

    expect(frame.hidden).toBe(false);
    expect(bubble).toHaveAttribute("aria-expanded", "true");
    expect(bubble).toHaveAttribute("aria-label", "Close the chat");
    expect(iframe()?.src).toBe(
      `${APP}/widget?key=${KEY}&lang=en&parent=${encodeURIComponent(location.origin)}`,
    );
    expect(iframe()?.title).toBe("Chat");

    bubble.click();
    expect(frame.hidden).toBe(true);
    bubble.click();
    expect(document.querySelectorAll("kbbot-chat")).toHaveLength(1);
    expect(frame.querySelectorAll("iframe")).toHaveLength(1); // the same chat, kept
  });

  it("tells the chat when it is opened, once the chat listens", () => {
    const { bubble, iframe } = embed();
    bubble.click();
    bubble.click();
    const chat = iframe()!.contentWindow!;
    const post = vi.spyOn(chat, "postMessage");
    bubble.click(); // open, but the chat does not listen yet
    expect(post).not.toHaveBeenCalled();

    message("kbbot:ready", window); // not from the chat
    expect(post).not.toHaveBeenCalled();
    message("kbbot:ready", chat);
    expect(post).toHaveBeenLastCalledWith({ type: "kbbot:opened" }, APP);

    bubble.click();
    bubble.click();
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("does not say it is open when the chat is ready while closed", () => {
    const { bubble, iframe } = embed();
    bubble.click();
    bubble.click();
    const chat = iframe()!.contentWindow!;
    const post = vi.spyOn(chat, "postMessage");
    message("kbbot:ready", chat);
    expect(post).not.toHaveBeenCalled();
  });

  it("closes when the chat asks, and only then", () => {
    const { bubble, frame, iframe } = embed();
    bubble.click();
    const chat = iframe()!.contentWindow!;

    message("kbbot:close", chat, "https://evil.example");
    message("kbbot:close", window);
    message("kbbot:other", chat);
    expect(frame.hidden).toBe(false);

    message("kbbot:close", chat);
    expect(frame.hidden).toBe(true);
    expect(bubble.getRootNode()).toBeInstanceOf(ShadowRoot);
    expect((bubble.getRootNode() as ShadowRoot).activeElement).toBe(bubble);
  });

  it("speaks Bangla when the site asks for it", () => {
    const { bubble, iframe } = embed("bn");
    expect(bubble).toHaveAttribute("aria-label", "চ্যাট খুলুন");
    bubble.click();
    expect(iframe()?.src).toContain("&lang=bn&");
    expect(iframe()?.title).toBe("চ্যাট");
  });

  it("says that it needs a key, and the chat says that it is not available", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { bubble, iframe } = embed(undefined, null);
    expect(warn).toHaveBeenCalledWith(expect.stringContaining("data-key"));
    bubble.click();
    expect(new URL(iframe()!.src).searchParams.get("key")).toBe("");
    warn.mockRestore();
  });

  it("passes the key on as it is, without letting it change the address", () => {
    const { bubble, iframe } = embed(undefined, "wk_a&parent=https://evil.example");
    bubble.click();
    const params = new URL(iframe()!.src).searchParams;
    expect(params.get("key")).toBe("wk_a&parent=https://evil.example");
    expect(params.getAll("parent")).toEqual([location.origin]);
  });

  it("adds the chat once, even if a page loads the script twice", () => {
    embed();
    embed();
    expect(document.querySelectorAll("kbbot-chat")).toHaveLength(1);
  });
});
