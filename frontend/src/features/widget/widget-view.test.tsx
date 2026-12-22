import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { ChatEvent } from "@/lib/api/chat";
import { setWidgetVisitorId } from "@/lib/api/identity";

import { WidgetView } from "./widget-view";

const SHOP = "https://shop.example";
const encoder = new TextEncoder();

interface Call {
  method: string;
  path: string;
  visitor: string | null;
}

/** Replaces `fetch` with a backend that answers every question with "Hi". */
function fakeBackend(conversations: Record<string, unknown> = {}): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request =
      input instanceof Request ? input : new Request(new URL(String(input), location.origin), init);
    const { pathname } = new URL(request.url);
    calls.push({
      method: request.method,
      path: pathname,
      visitor: request.headers.get("x-kbbot-widget-visitor"),
    });
    if (request.method === "POST" && pathname === "/api/v1/chat") return answer();
    const id = /^\/api\/v1\/conversations\/(.+)$/.exec(pathname)?.[1];
    if (id && conversations[id]) return Response.json(conversations[id]);
    return Response.json(
      { type: "urn:kbbot:problem:not-found", status: 404 },
      { status: 404, headers: { "content-type": "application/problem+json" } },
    );
  });
  return calls;
}

function answer(): Response {
  const events: ChatEvent[] = [
    { type: "meta", conversation_id: "c1", message_id: "m1", language: "en", route: "rag" },
    { type: "token", text: "Hi" },
    { type: "done", message_id: "m1", answered: true },
  ];
  const body = events.map((e) => `event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`).join("");
  return new Response(encoder.encode(body), {
    headers: { "content-type": "text/event-stream; charset=utf-8" },
  });
}

const STORED = {
  id: "c1",
  title: "Hello",
  created_at: "2026-12-22T10:00:00Z",
  updated_at: "2026-12-22T10:00:00Z",
  has_more: false,
  messages: [
    { id: "u1", role: "user", content: "Hello", created_at: "2026-12-22T10:00:00Z", citations: [] },
    {
      id: "a1",
      role: "assistant",
      content: "Hi",
      created_at: "2026-12-22T10:00:01Z",
      citations: [],
    },
  ],
};

function showWidget(parentOrigin: string | null = SHOP, language: "en" | "bn" | null = null) {
  return render(
    <Providers language="en">
      <WidgetView parentOrigin={parentOrigin} language={language} />
    </Providers>,
  );
}

const saved = () => JSON.parse(localStorage.getItem("kbbot_widget") ?? "null");
const messages = () => within(screen.getByRole("main"));

beforeEach(() => {
  localStorage.clear();
  setWidgetVisitorId(null);
  document.documentElement.lang = "en";
});

describe("WidgetView", () => {
  it("asks with its own visitor id, and opens the same conversation on the next visit", async () => {
    const calls = fakeBackend({ c1: STORED });
    const first = showWidget();
    await userEvent.type(screen.getByRole("textbox", { name: "Your question" }), "Hello{Enter}");
    expect(await messages().findByText("Hi")).toBeInTheDocument();
    const { visitor } = saved();
    expect(visitor).toMatch(/^[0-9a-f-]{36}$/);
    expect(calls).toEqual([{ method: "POST", path: "/api/v1/chat", visitor }]);
    await waitFor(() => expect(saved().conversation).toBe("c1"));
    first.unmount();

    showWidget();

    expect(await messages().findByText("Hi")).toBeInTheDocument();
    expect(messages().getByText("Hello")).toBeInTheDocument();
    expect(calls.at(-1)).toEqual({ method: "GET", path: "/api/v1/conversations/c1", visitor });
  });

  it("forgets a conversation that is gone", async () => {
    const visitor = "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b";
    localStorage.setItem("kbbot_widget", JSON.stringify({ visitor, conversation: "gone" }));
    fakeBackend();
    showWidget();

    expect(await screen.findByText(/no longer exists/)).toBeInTheDocument();
    await waitFor(() => expect(saved()).toEqual({ visitor, conversation: null }));
  });

  it("starts a new chat, forgets the old one, and puts the cursor in the question box", async () => {
    fakeBackend({ c1: STORED });
    localStorage.setItem(
      "kbbot_widget",
      JSON.stringify({ visitor: "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b", conversation: "c1" }),
    );
    showWidget();
    await messages().findByText("Hi");

    await userEvent.click(screen.getByRole("button", { name: "New chat" }));

    expect(screen.getByRole("heading", { name: "How can I help?" })).toBeInTheDocument();
    expect(saved().conversation).toBeNull();
    expect(screen.getByRole("textbox", { name: "Your question" })).toHaveFocus();
  });

  it("tells the embedding page that it listens, and asks it to close the chat", async () => {
    fakeBackend();
    const post = vi.spyOn(window, "postMessage"); // in a test the parent is the window itself
    showWidget();
    expect(post).toHaveBeenCalledWith({ type: "kbbot:ready" }, SHOP);

    await userEvent.click(screen.getByRole("button", { name: "Close the chat" }));

    expect(post).toHaveBeenCalledWith({ type: "kbbot:close" }, SHOP);
  });

  it("has no close button and sends nothing when it is opened on its own", () => {
    fakeBackend();
    const post = vi.spyOn(window, "postMessage");
    showWidget(null);
    expect(post).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Close the chat" })).toBeNull();
  });

  it("puts the cursor in the question box when the page opens it, and only then", async () => {
    fakeBackend();
    showWidget();
    const box = screen.getByRole("textbox", { name: "Your question" });
    const send = (origin: string, source: Window | null, type = "kbbot:opened") =>
      window.dispatchEvent(new MessageEvent("message", { data: { type }, origin, source }));

    send("https://evil.example", window);
    send(SHOP, null);
    send(SHOP, window, "kbbot:other");
    expect(box).not.toHaveFocus();

    send(SHOP, window);
    expect(box).toHaveFocus();
  });

  it("speaks the language the embedding page asked for", () => {
    fakeBackend();
    showWidget(SHOP, "bn");
    expect(screen.getByRole("textbox", { name: "আপনার প্রশ্ন" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "চ্যাট বন্ধ করুন" })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("bn");
  });
});
