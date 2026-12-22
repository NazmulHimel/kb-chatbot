import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { ChatEvent } from "@/lib/api/chat";
import { setWidgetTokenSource } from "@/lib/api/identity";

import { WidgetView } from "./widget-view";

const SHOP = "https://shop.example";
const KEY = "wk_0123456789abcdefghij";
const TOKEN = "e30.e30.sig";
const encoder = new TextEncoder();

interface Call {
  method: string;
  path: string;
  token: string | null;
  body?: unknown;
}

interface BackendOptions {
  conversations?: Record<string, unknown>;
  /** The status of the session start; 200 gives a token. */
  sessionStatus?: number;
  allowShopData?: boolean;
}

/** Replaces `fetch` with a backend that answers every question with "Hi". */
function fakeBackend({
  conversations = {},
  sessionStatus = 200,
  allowShopData = false,
}: BackendOptions = {}): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request =
      input instanceof Request ? input : new Request(new URL(String(input), location.origin), init);
    const { pathname } = new URL(request.url);
    const call: Call = {
      method: request.method,
      path: pathname,
      token: request.headers.get("x-kbbot-widget-token"),
    };
    calls.push(call);
    if (request.method === "POST" && pathname === "/api/v1/widget/sessions") {
      call.body = await request.json();
      if (sessionStatus !== 200) {
        return Response.json({ status: sessionStatus }, { status: sessionStatus });
      }
      const expires = new Date(Date.now() + 30 * 60_000).toISOString();
      return Response.json({
        access_token: TOKEN,
        expires_at: expires,
        allow_shop_data: allowShopData,
      });
    }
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

function showWidget(
  parentOrigin: string | null = SHOP,
  language: "en" | "bn" | null = null,
  widgetKey: string | null = KEY,
) {
  return render(
    <Providers language="en">
      <WidgetView parentOrigin={parentOrigin} widgetKey={widgetKey} language={language} />
    </Providers>,
  );
}

const questionBox = () => screen.findByRole("textbox", { name: "Your question" });

const saved = () => JSON.parse(localStorage.getItem("kbbot_widget") ?? "null");
const messages = () => within(screen.getByRole("main"));

beforeEach(() => {
  localStorage.clear();
  setWidgetTokenSource(null);
  document.documentElement.lang = "en";
});

describe("WidgetView", () => {
  it("asks with a token for its key and visitor, and opens the same conversation next time", async () => {
    const calls = fakeBackend({ conversations: { c1: STORED } });
    const first = showWidget();
    expect(screen.getByRole("status")).toHaveTextContent("Starting the chat…");
    await userEvent.type(await questionBox(), "Hello{Enter}");
    expect(await messages().findByText("Hi")).toBeInTheDocument();
    const { visitor } = saved();
    expect(visitor).toMatch(/^[0-9a-f-]{36}$/);
    expect(calls).toEqual([
      {
        method: "POST",
        path: "/api/v1/widget/sessions",
        token: "",
        body: { key: KEY, origin: SHOP, visitor_id: visitor },
      },
      { method: "POST", path: "/api/v1/chat", token: TOKEN },
    ]);
    await waitFor(() => expect(saved().conversation).toBe("c1"));
    first.unmount();

    showWidget();
    await questionBox();

    expect(await messages().findByText("Hi")).toBeInTheDocument();
    expect(messages().getByText("Hello")).toBeInTheDocument();
    expect(calls.at(-1)).toEqual({ method: "GET", path: "/api/v1/conversations/c1", token: TOKEN });
    expect(calls.filter((call) => call.path === "/api/v1/widget/sessions")).toHaveLength(2);
  });

  it("asks for its own site when it is opened on its own", async () => {
    const calls = fakeBackend();
    showWidget(null);
    await questionBox();
    expect(calls[0]?.body).toMatchObject({ origin: location.origin });
  });

  it.each([403, 404, 422])("is not available when the key may not be used (%i)", async (status) => {
    const calls = fakeBackend({ sessionStatus: status });
    showWidget();
    expect(await screen.findByText("This chat is not available on this site.")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "New chat" })).toBeNull();
    expect(screen.getByRole("button", { name: "Close the chat" })).toBeInTheDocument();
    expect(calls).toHaveLength(1);
  });

  it("is not available without a key, and asks nothing", () => {
    const calls = fakeBackend();
    showWidget(SHOP, null, null);
    expect(screen.getByText("This chat is not available on this site.")).toBeInTheDocument();
    expect(calls).toEqual([]);
  });

  it("can be started again when the server failed", async () => {
    const calls = fakeBackend({ sessionStatus: 503 });
    showWidget();
    expect(await screen.findByRole("alert")).toHaveTextContent("The chat could not be started.");

    fakeBackend();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await questionBox()).toBeInTheDocument();
    expect(calls).toHaveLength(1);
  });

  it("offers questions it can answer: from documents only, unless the key allows shop data", async () => {
    fakeBackend();
    const first = showWidget();
    await questionBox();
    expect(screen.getByRole("button", { name: "How do I ask for a refund?" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delivered last month/ })).toBeNull();
    first.unmount();

    fakeBackend({ allowShopData: true });
    showWidget();
    await questionBox();
    expect(screen.getByRole("button", { name: /delivered last month/ })).toBeInTheDocument();
  });

  it("asks for a new token when the backend refuses the old one", async () => {
    fakeBackend();
    showWidget();
    await questionBox();
    // The backend was restarted with another secret: it refuses the token.
    vi.stubGlobal("fetch", async () =>
      Response.json(
        { type: "urn:kbbot:problem:unauthenticated", status: 401 },
        { status: 401, headers: { "content-type": "application/problem+json" } },
      ),
    );
    await userEvent.type(await questionBox(), "Hello{Enter}");
    await screen.findByRole("alert");

    const calls = fakeBackend();
    await userEvent.type(await questionBox(), "Hello again{Enter}");

    expect(await messages().findByText("Hi")).toBeInTheDocument();
    expect(calls.map(({ path, token }) => [path, token])).toEqual([
      ["/api/v1/widget/sessions", ""],
      ["/api/v1/chat", TOKEN],
    ]);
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
    fakeBackend({ conversations: { c1: STORED } });
    localStorage.setItem(
      "kbbot_widget",
      JSON.stringify({ visitor: "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b", conversation: "c1" }),
    );
    showWidget();
    await questionBox();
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

  it("has no close button and sends nothing when it is opened on its own", async () => {
    fakeBackend();
    const post = vi.spyOn(window, "postMessage");
    showWidget(null);
    await questionBox();
    expect(post).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Close the chat" })).toBeNull();
  });

  it("puts the cursor in the question box when the page opens it, and only then", async () => {
    fakeBackend();
    showWidget();
    const box = await questionBox();
    const send = (origin: string, source: Window | null, type = "kbbot:opened") =>
      window.dispatchEvent(new MessageEvent("message", { data: { type }, origin, source }));

    send("https://evil.example", window);
    send(SHOP, null);
    send(SHOP, window, "kbbot:other");
    expect(box).not.toHaveFocus();

    send(SHOP, window);
    expect(box).toHaveFocus();
  });

  it("puts the cursor in the question box once it is there, when the page opened it before", async () => {
    fakeBackend();
    showWidget();
    window.dispatchEvent(
      new MessageEvent("message", { data: { type: "kbbot:opened" }, origin: SHOP, source: window }),
    );
    expect(screen.getByRole("status")).toBeInTheDocument();

    expect(await questionBox()).toHaveFocus();
  });

  it("speaks the language the embedding page asked for", async () => {
    fakeBackend();
    showWidget(SHOP, "bn");
    expect(await screen.findByRole("textbox", { name: "আপনার প্রশ্ন" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "চ্যাট বন্ধ করুন" })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("bn");
  });
});
