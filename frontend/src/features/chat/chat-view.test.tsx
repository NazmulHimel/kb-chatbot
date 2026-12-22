import { render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { ChatEvent } from "@/lib/api/chat";
import type { components } from "@/lib/api/schema";

import { router } from "../../../tests/next-navigation";
import type { Citation } from "./chat-state";
import { ChatView } from "./chat-view";

vi.mock("next/navigation", () => import("../../../tests/next-navigation"));
vi.mock("next/link", () => import("../../../tests/next-link"));

const navigation = vi.hoisted(() => ({ goTo: vi.fn(), goToLogin: vi.fn() }));
vi.mock("@/lib/auth/navigation", () => navigation);

type Summary = components["schemas"]["ConversationSummary"];
type Stored = components["schemas"]["MessageOut"];

beforeEach(() => {
  navigation.goTo.mockClear();
  navigation.goToLogin.mockClear();
  window.history.replaceState(null, "", "/chat");
  document.cookie = "kbbot_language=; max-age=0; path=/";
});

// --------------------------------------------------------------------------- a fake backend

type Handler = (request: Request) => Response | Promise<Response>;

interface Call {
  method: string;
  path: string;
  body: unknown;
  signal: AbortSignal;
}

/**
 * Replaces `fetch`: answers like the forwarding route would, and records every call except
 * those for the list of conversations, which go to `lists`. The list is empty by default.
 */
function fakeBackend(routes: Record<string, Handler>): Call[] & { lists: URL[] } {
  const calls = Object.assign([] as Call[], { lists: [] as URL[] });
  const handlers: Record<string, Handler> = {
    "GET /api/v1/conversations": () => Response.json({ items: [], next: null }),
    ...routes,
  };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request =
      input instanceof Request ? input : new Request(new URL(String(input), location.origin), init);
    // Like the real `fetch`, a request stopped before the answer arrives fails.
    await Promise.resolve();
    request.signal.throwIfAborted();
    const url = new URL(request.url);
    const { pathname } = url;
    const handler = handlers[`${request.method} ${pathname}`];
    if (request.method === "GET" && pathname === "/api/v1/conversations") {
      calls.lists.push(url);
      return handler!(request);
    }
    const text = request.method === "GET" ? "" : await request.clone().text();
    calls.push({
      method: request.method,
      path: pathname,
      body: text ? JSON.parse(text) : undefined,
      signal: request.signal,
    });
    if (handler) return handler(request);
    return problem(404, "not-found");
  });
  return calls;
}

function problem(status: number, code: string): Response {
  return Response.json(
    { type: `urn:kbbot:problem:${code}`, status },
    { status, headers: { "content-type": "application/problem+json" } },
  );
}

const encoder = new TextEncoder();

/** An answer as an event stream. `open` keeps it running until the request is aborted. */
function answer(
  events: ChatEvent[],
  { open = false, signal }: { open?: boolean; signal?: AbortSignal } = {},
) {
  const frames = events.map((e) => `event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`).join("");
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(frames));
      if (!open) return controller.close();
      signal?.addEventListener("abort", () => controller.error(signal.reason));
    },
  });
  return new Response(body, { headers: { "content-type": "text/event-stream; charset=utf-8" } });
}

const meta = (message_id = "m1"): ChatEvent => ({
  type: "meta",
  conversation_id: "c1",
  message_id,
  language: "en",
  route: "rag",
});
const token = (text: string): ChatEvent => ({ type: "token", text });
const done = (message_id = "m1"): ChatEvent => ({ type: "done", message_id, answered: true });

const UPLOAD: Citation = {
  index: 1,
  title: "Returns policy",
  uri: "upload://returns.md",
  chunk_id: "ch1",
  snippet: "Within 7 days",
};
const CHANGED: Citation = {
  index: 2,
  title: "Old terms",
  uri: "upload://terms.md",
  chunk_id: "ch-gone",
  snippet: "Returns within 30 days",
};
const SQL: ChatEvent = {
  type: "sql",
  sql: "SELECT COUNT(*) AS n FROM orders",
  columns: ["n"],
  rows: [[42]],
  truncated: false,
};

// --------------------------------------------------------------------------- helpers

function showChat() {
  render(
    <Providers language="en">
      <ChatView email="ana@example.com" />
    </Providers>,
  );
  return screen.getByRole("textbox", { name: "Your question" });
}

/** The messages; the finished answer is also in a live region for screen readers. */
function messages() {
  return within(screen.getByRole("main"));
}

async function ask(question: string) {
  await userEvent.type(
    screen.getByRole("textbox", { name: "Your question" }),
    `${question}{Enter}`,
  );
}

// --------------------------------------------------------------------------- tests

describe("ChatView", () => {
  it("streams the answer with its sources and shop data, and continues the conversation", async () => {
    const calls = fakeBackend({
      "POST /api/v1/chat": () =>
        answer([
          meta(),
          SQL,
          token("Within 7 days "),
          token("[1]."),
          { type: "citations", items: [UPLOAD] },
          done(),
        ]),
    });
    showChat();

    await ask("How can I return an item?");

    expect(await screen.findByRole("button", { name: "Helpful" })).toBeInTheDocument();
    expect(messages().getByText("How can I return an item?")).toBeInTheDocument();
    expect(messages().getByText(/Within 7 days/)).toBeInTheDocument();
    // The chip in the text and the entry in the list of sources.
    expect(screen.getAllByRole("button", { name: "Source 1: Returns policy" })).toHaveLength(2);
    expect(messages().getByText("SQL used")).toBeInTheDocument();
    expect(calls[0]).toMatchObject({
      method: "POST",
      path: "/api/v1/chat",
      body: { question: "How can I return an item?", conversation_id: null },
    });

    await ask("And without a receipt?");
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Helpful" })).toHaveLength(2));
    expect(calls[1]?.body).toEqual({ question: "And without a receipt?", conversation_id: "c1" });
  });

  it("asks one of the example questions", async () => {
    const calls = fakeBackend({ "POST /api/v1/chat": () => answer([meta(), token("Hi"), done()]) });
    showChat();
    await userEvent.click(screen.getByRole("button", { name: "How can I cancel my order?" }));
    expect(await messages().findByText("Hi")).toBeInTheDocument();
    expect(calls[0]?.body).toMatchObject({ question: "How can I cancel my order?" });
  });

  it("stops an answer, keeps its text, and asks again in the same conversation", async () => {
    let call = 0;
    const calls = fakeBackend({
      "POST /api/v1/chat": (request) =>
        ++call === 1
          ? answer([meta(), token("Within")], { open: true, signal: request.signal })
          : answer([meta("m2"), token("Again"), done("m2")]),
    });
    showChat();
    await ask("Returns?");
    expect(await messages().findByText("Within")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Stop" }));

    expect(await messages().findByText("Stopped before the end.")).toBeInTheDocument();
    expect(messages().getByText("Within")).toBeInTheDocument();
    expect(calls[0]?.signal.aborted).toBe(true);
    expect(screen.queryByRole("button", { name: "Helpful" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await messages().findByText("Again")).toBeInTheDocument();
    // The backend has the first question already, so the page shows it twice as well.
    expect(messages().getAllByText("Returns?")).toHaveLength(2);
    expect(calls[1]?.body).toEqual({ question: "Returns?", conversation_id: "c1" });
  });

  it("replaces a question the backend refused before answering when it is asked again", async () => {
    let call = 0;
    fakeBackend({
      "POST /api/v1/chat": () =>
        ++call === 1
          ? problem(503, "llm-unavailable")
          : answer([meta(), token("Now it works"), done()]),
    });
    showChat();
    await ask("Returns?");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The assistant is not available right now.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await messages().findByText("Now it works")).toBeInTheDocument();
    expect(messages().getAllByText("Returns?")).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("offers to try again only for the last answer", async () => {
    let call = 0;
    fakeBackend({
      "POST /api/v1/chat": () =>
        ++call === 1 ? problem(503, "llm-unavailable") : answer([meta(), token("Fine"), done()]),
    });
    showChat();
    await ask("First");
    await screen.findByRole("button", { name: "Try again" });

    await ask("Second");

    expect(await messages().findByText("Fine")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("not available");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it.each([
    [
      "the backend's own message",
      () =>
        answer([meta(), { type: "error", code: "internal-error", message: "Sorry, that failed." }]),
      "Sorry, that failed.",
    ],
    ["a broken connection", () => answer([meta(), token("Wit")]), "The connection broke off"],
    ["too many questions", () => problem(429, "rate-limited"), "Too many questions at once."],
    [
      "no connection",
      () => {
        throw new TypeError("Failed to fetch");
      },
      "The server cannot be reached.",
    ],
  ])("explains a failed answer with %s", async (_case, handler, text) => {
    fakeBackend({ "POST /api/v1/chat": handler });
    showChat();
    await ask("Returns?");
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("shows an uploaded source in the side panel, or what the answer used if it changed", async () => {
    fakeBackend({
      "POST /api/v1/chat": () =>
        answer([
          meta(),
          token("Within 7 days [1], earlier 30 [2]."),
          { type: "citations", items: [UPLOAD, CHANGED] },
          done(),
        ]),
      "GET /api/v1/chunks/ch1": () =>
        Response.json({
          id: "ch1",
          title: "Returns policy",
          heading_path: ["Returns", "Rules"],
          uri: "upload://returns.md",
          text: "Bring the item back **within 7 days**.",
        }),
    });
    showChat();
    await ask("Returns?");
    const [chip] = await screen.findAllByRole("button", { name: "Source 1: Returns policy" });

    await userEvent.click(chip!);
    const panel = await screen.findByRole("dialog");
    expect(within(panel).getByRole("heading", { name: "Returns policy" })).toBeInTheDocument();
    expect(await within(panel).findByText("within 7 days")).toBeInTheDocument();
    expect(within(panel).getByText("Returns › Rules")).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await userEvent.click(screen.getAllByRole("button", { name: "Source 2: Old terms" })[0]!);
    const changed = await screen.findByRole("dialog");
    expect(await within(changed).findByText(/has changed since the answer/)).toBeInTheDocument();
    expect(within(changed).getByText("Returns within 30 days")).toBeInTheDocument();
  });

  it("shows the query behind the shop data as it is, not as Markdown", async () => {
    const query = "SELECT COUNT(*) AS n, 2*3 AS six FROM orders";
    fakeBackend({
      "POST /api/v1/chat": () =>
        answer([
          meta(),
          token("42 orders [1]."),
          {
            type: "citations",
            items: [
              { index: 1, title: "Shop database", uri: null, chunk_id: null, snippet: query },
            ],
          },
          done(),
        ]),
    });
    showChat();
    await ask("How many orders?");
    const [chip] = await screen.findAllByRole("button", { name: "Source 1: Shop database" });

    await userEvent.click(chip!);

    const panel = await screen.findByRole("dialog");
    expect(within(panel).getByText(query).tagName).toBe("PRE");
  });

  it("records a vote, a comment, and a changed vote", async () => {
    const calls = fakeBackend({
      "POST /api/v1/chat": () => answer([meta(), token("Within 7 days."), done()]),
      "POST /api/v1/messages/m1/feedback": async (request) =>
        Response.json({
          message_id: "m1",
          created_at: "2026-12-22T10:00:00Z",
          comment: null,
          ...(await request.json()),
        }),
    });
    showChat();
    await ask("Returns?");
    const up = await screen.findByRole("button", { name: "Helpful" });

    await userEvent.click(up);
    expect(up).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(calls).toHaveLength(2));
    await userEvent.click(up); // the same vote again changes nothing
    await userEvent.click(screen.getByRole("button", { name: "Add a comment" }));
    const comment = screen.getByRole("textbox", { name: "Comment (optional)" });
    await userEvent.type(comment, "Clear and short");
    await userEvent.click(within(comment.closest("form")!).getByRole("button", { name: "Send" }));
    expect(await messages().findByText("Thank you for your feedback.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Not helpful" }));
    await waitFor(() => expect(calls).toHaveLength(4));
    expect(up).toHaveAttribute("aria-pressed", "false");
    expect(calls.slice(1).map((c) => [c.path, c.body])).toEqual([
      ["/api/v1/messages/m1/feedback", { rating: "up" }],
      ["/api/v1/messages/m1/feedback", { rating: "up", comment: "Clear and short" }],
      ["/api/v1/messages/m1/feedback", { rating: "down" }],
    ]);
  });

  it("takes a vote back that could not be saved, and says so", async () => {
    fakeBackend({
      "POST /api/v1/chat": () => answer([meta(), token("Within 7 days."), done()]),
      "POST /api/v1/messages/m1/feedback": () => problem(500, "internal-error"),
    });
    showChat();
    await ask("Returns?");
    const down = await screen.findByRole("button", { name: "Not helpful" });

    await userEvent.click(down);

    expect(
      await screen.findByText("Your rating could not be saved. Please try again."),
    ).toBeInTheDocument();
    expect(down).toHaveAttribute("aria-pressed", "false");
  });

  it("starts a new conversation", async () => {
    const calls = fakeBackend({ "POST /api/v1/chat": () => answer([meta(), token("Hi"), done()]) });
    showChat();
    await ask("Hello");
    await messages().findByText("Hi");

    await userEvent.click(screen.getByRole("link", { name: "New chat" }));
    expect(screen.getByRole("heading", { name: "How can I help?" })).toBeInTheDocument();
    await ask("Hello again");
    await messages().findByText("Hi");
    expect(calls[1]?.body).toEqual({ question: "Hello again", conversation_id: null });
  });
});

// --------------------------------------------------------------------------- conversations

const AT = "2026-12-21T10:00:00Z";
const summary = (id: string, title: string | null): Summary => ({
  id,
  title,
  created_at: AT,
  updated_at: AT,
});

function stored(fields: Partial<Stored> & Pick<Stored, "id" | "role" | "content">): Stored {
  return { created_at: AT, citations: [], ...fields };
}

function conversation(id: string, messages: Stored[], hasMore = false) {
  return () =>
    Response.json({ id, title: null, created_at: AT, updated_at: AT, messages, has_more: hasMore });
}

const list =
  (items: Summary[], next: string | null = null) =>
  () =>
    Response.json({ items, next });

/** An answer whose events the test sends one by one. */
function controlledAnswer() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) });
  return {
    response: () =>
      new Response(body, { headers: { "content-type": "text/event-stream; charset=utf-8" } }),
    send: (e: ChatEvent) =>
      controller.enqueue(encoder.encode(`event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`)),
    end: () => controller.close(),
  };
}

function liveRegion(): HTMLElement {
  const regions = document.querySelectorAll<HTMLElement>('div[aria-live="polite"]');
  expect(regions).toHaveLength(1);
  return regions[0]!;
}

function nav() {
  return within(screen.getAllByRole("navigation", { name: "Conversations" })[0]!);
}

describe("ChatView conversations", () => {
  it("gives a new chat its own address and adds it to the list", async () => {
    let saved = false;
    const calls = fakeBackend({
      "GET /api/v1/conversations": () =>
        Response.json({ items: saved ? [summary("c1", "Hello")] : [], next: null }),
      "POST /api/v1/chat": () => {
        saved = true;
        return answer([meta(), token("Hi"), done()]);
      },
    });
    showChat();
    expect(await nav().findByText("No conversations yet.")).toBeInTheDocument();

    await ask("Hello");

    await messages().findByText("Hi");
    await waitFor(() => expect(window.location.pathname).toBe("/chat/c1"));
    const link = await nav().findByRole("link", { name: "Hello" });
    expect(link).toHaveAttribute("href", "/chat/c1");
    expect(link).toHaveAttribute("aria-current", "page");
    // The answer stays; the new address does not open the conversation again.
    expect(messages().getByText("Hi")).toBeInTheDocument();
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/chat"]);
  });

  it("reopens a conversation from its address, with its votes and the query of its shop data", async () => {
    window.history.replaceState(null, "", "/chat/c9");
    const calls = fakeBackend({
      "GET /api/v1/conversations/c9": conversation(
        "c9",
        [
          stored({ id: "u1", role: "user", content: "How many orders?" }),
          stored({
            id: "a1",
            role: "assistant",
            content: "42 orders.",
            sql: "SELECT COUNT(*) FROM orders",
            row_count: 1,
            rating: "up",
            route: "sql",
            language: "en",
          }),
          stored({ id: "u2", role: "user", content: "And returns?" }),
          stored({ id: "a2", role: "assistant", content: "Within", error: "stopped" }),
        ],
        true,
      ),
      "POST /api/v1/chat": () => answer([meta("m3"), token("Next answer"), done("m3")]),
    });
    showChat();
    expect(screen.getByText("Loading the conversation…")).toBeInTheDocument();

    expect(await messages().findByText("42 orders.")).toBeInTheDocument();
    expect(screen.queryByText("Loading the conversation…")).toBeNull();
    expect(
      messages().getByText("Older messages of this conversation are not shown."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Helpful" })).toHaveAttribute("aria-pressed", "true");
    expect(messages().getByText("Stopped before the end.")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(1);
    await userEvent.click(messages().getByText("SQL used"));
    expect(messages().getByText("SELECT COUNT(*) FROM orders")).toBeVisible();
    expect(messages().getByText("· 1 row")).toBeInTheDocument();
    expect(messages().getByText(/rows of earlier answers are not kept/)).toBeVisible();
    expect(calls[0]?.path).toBe("/api/v1/conversations/c9");
    // Answers that were already there are not read out.
    expect(liveRegion()).toBeEmptyDOMElement();

    await ask("Next?");
    expect(await messages().findByText("Next answer")).toBeInTheDocument();
    expect(calls[1]?.body).toEqual({ question: "Next?", conversation_id: "c9" });
  });

  it("opens a conversation in strict mode, which mounts the page twice in development", async () => {
    window.history.replaceState(null, "", "/chat/c9");
    fakeBackend({
      "GET /api/v1/conversations/c9": conversation("c9", [
        stored({ id: "u1", role: "user", content: "Returns?" }),
        stored({ id: "a1", role: "assistant", content: "Within 7 days." }),
      ]),
    });
    render(
      <StrictMode>
        <Providers language="en">
          <ChatView email="ana@example.com" />
        </Providers>
      </StrictMode>,
    );

    expect(await messages().findByText("Within 7 days.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("lists the visitor's conversations, loads older ones and opens one", async () => {
    window.history.replaceState(null, "", "/chat/c1");
    const calls = fakeBackend({
      "GET /api/v1/conversations": (request) =>
        new URL(request.url).searchParams.get("before") === "cursor-1"
          ? list([summary("c3", "Old one")])()
          : list([summary("c1", "Returns?"), summary("c2", null)], "cursor-1")(),
      "GET /api/v1/conversations/c1": conversation("c1", [
        stored({ id: "u1", role: "user", content: "Returns?" }),
        stored({ id: "a1", role: "assistant", content: "Within 7 days." }),
      ]),
      "GET /api/v1/conversations/c2": conversation("c2", [
        stored({ id: "u2", role: "user", content: "Payment?" }),
        stored({ id: "a2", role: "assistant", content: "By card." }),
      ]),
    });
    showChat();
    expect(await messages().findByText("Within 7 days.")).toBeInTheDocument();
    const current = await nav().findByRole("link", { name: "Returns?" });
    expect(current).toHaveAttribute("aria-current", "page");

    await userEvent.click(nav().getByRole("button", { name: "Show older" }));
    expect(await nav().findByRole("link", { name: "Old one" })).toBeInTheDocument();
    expect(calls.lists.map((url) => url.searchParams.get("before"))).toEqual([null, "cursor-1"]);
    expect(nav().queryByRole("button", { name: "Show older" })).toBeNull();

    const untitled = nav().getByRole("link", { name: "Untitled conversation" });
    await userEvent.click(untitled);

    expect(window.location.pathname).toBe("/chat/c2");
    expect(await messages().findByText("By card.")).toBeInTheDocument();
    expect(messages().queryByText("Within 7 days.")).toBeNull();
    expect(untitled).toHaveAttribute("aria-current", "page");
    expect(current).not.toHaveAttribute("aria-current");
  });

  it("says when the list cannot be loaded, and loads it again", async () => {
    let broken = true;
    fakeBackend({
      "GET /api/v1/conversations": () =>
        broken ? problem(503, "unavailable") : list([summary("c1", "Returns?")])(),
    });
    showChat();
    // The page tries once more by itself, a second later.
    expect(
      await nav().findByText("The conversations could not be loaded.", {}, { timeout: 3000 }),
    ).toBeInTheDocument();

    broken = false;
    await userEvent.click(nav().getByRole("button", { name: "Try again" }));

    expect(await nav().findByRole("link", { name: "Returns?" })).toBeInTheDocument();
  });

  it("says when a conversation does not exist, and sends nothing into it", async () => {
    window.history.replaceState(null, "", "/chat/gone");
    const calls = fakeBackend({});
    const box = showChat();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This conversation no longer exists.",
    );
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    await userEvent.type(box, "Hello{Enter}");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/conversations/gone"]);
  });

  it("loads a conversation again that could not be loaded", async () => {
    window.history.replaceState(null, "", "/chat/c5");
    let call = 0;
    fakeBackend({
      "GET /api/v1/conversations/c5": () =>
        ++call === 1
          ? problem(500, "internal-error")
          : conversation("c5", [stored({ id: "u1", role: "user", content: "Hello" })])(),
      "POST /api/v1/chat": () => answer([meta(), token("Hi"), done()]),
    });
    showChat();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The conversation could not be loaded.",
    );

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await messages().findByText("Hello")).toBeInTheDocument();
    // A question without a saved answer.
    expect(messages().getByText("This answer was not completed.")).toBeInTheDocument();

    // The backend has that question, so asking it again shows it twice, as the backend does.
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await messages().findByText("Hi")).toBeInTheDocument();
    expect(messages().getAllByText("Hello")).toHaveLength(2);
  });

  it("starts a new chat from a conversation, with the cursor in the question box", async () => {
    window.history.replaceState(null, "", "/chat/c9");
    const calls = fakeBackend({
      "GET /api/v1/conversations/c9": conversation("c9", [
        stored({ id: "u1", role: "user", content: "Returns?" }),
        stored({ id: "a1", role: "assistant", content: "Within 7 days." }),
      ]),
      "POST /api/v1/chat": () => answer([meta(), token("Hi"), done()]),
    });
    const box = showChat();
    await messages().findByText("Within 7 days.");

    await userEvent.click(screen.getByRole("link", { name: "New chat" }));

    expect(window.location.pathname).toBe("/chat");
    expect(screen.getByRole("heading", { name: "How can I help?" })).toBeInTheDocument();
    expect(box).toHaveFocus();
    await userEvent.keyboard("Hello{Enter}");
    await messages().findByText("Hi");
    expect(calls.at(-1)?.body).toEqual({ question: "Hello", conversation_id: null });
  });

  it("stops a running answer when another conversation is opened", async () => {
    const calls = fakeBackend({
      "GET /api/v1/conversations": list([summary("c2", "Payment?")]),
      "POST /api/v1/chat": (request) =>
        answer([meta(), token("Within")], { open: true, signal: request.signal }),
      "GET /api/v1/conversations/c2": conversation("c2", [
        stored({ id: "u2", role: "user", content: "Payment?" }),
        stored({ id: "a2", role: "assistant", content: "By card." }),
      ]),
    });
    showChat();
    await ask("Returns?");
    await messages().findByText("Within");

    await userEvent.click(await nav().findByRole("link", { name: "Payment?" }));

    expect(await messages().findByText("By card.")).toBeInTheDocument();
    expect(calls[0]?.signal.aborted).toBe(true);
    expect(messages().queryByText("Within")).toBeNull();
    expect(messages().queryByText("Stopped before the end.")).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("reads the finished answer to a screen reader, not each piece as it arrives", async () => {
    const stream = controlledAnswer();
    fakeBackend({ "POST /api/v1/chat": stream.response });
    showChat();
    await ask("Returns?");

    stream.send(meta());
    stream.send(token("Within 7 days "));
    await messages().findByText(/Within 7 days/);
    expect(liveRegion()).toBeEmptyDOMElement();
    expect(
      messages()
        .getByText(/Within 7 days/)
        .closest("[aria-busy]"),
    ).toHaveAttribute("aria-busy", "true");

    stream.send(token("[1]."));
    stream.send({ type: "citations", items: [UPLOAD] });
    stream.send(done());
    stream.end();

    await waitFor(() => expect(liveRegion()).toHaveTextContent("Within 7 days 1."));
    expect(liveRegion().firstElementChild).toHaveAttribute("lang", "en");
  });

  it("does not read out a stopped answer", async () => {
    fakeBackend({
      "POST /api/v1/chat": (request) =>
        answer([meta(), token("Within")], { open: true, signal: request.signal }),
    });
    showChat();
    await ask("Returns?");
    await messages().findByText("Within");

    await userEvent.click(screen.getByRole("button", { name: "Stop" }));

    expect(await messages().findByText("Stopped before the end.")).toBeInTheDocument();
    expect(liveRegion()).toBeEmptyDOMElement();
  });

  it("shows the list in a drawer on phones, which closes when a conversation is chosen", async () => {
    fakeBackend({
      "GET /api/v1/conversations": list([summary("c2", "Payment?")]),
      "GET /api/v1/conversations/c2": conversation("c2", []),
    });
    showChat();

    await userEvent.click(screen.getByRole("button", { name: "Show conversations" }));
    const drawer = await screen.findByRole("dialog", { name: "Conversations" });
    await userEvent.click(await within(drawer).findByRole("link", { name: "Payment?" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(window.location.pathname).toBe("/chat/c2");
  });

  it("lets the keyboard skip to the question box", async () => {
    fakeBackend({});
    const box = showChat();

    await userEvent.tab();
    const skip = screen.getByRole("link", { name: "Skip to the question box" });
    expect(skip).toHaveFocus();
    expect(skip).toHaveAttribute("href", `#${box.id}`);
  });

  it("switches the language of the interface", async () => {
    fakeBackend({});
    showChat();
    const switcher = within(screen.getByRole("group", { name: "Language" }));
    expect(switcher.getByRole("button", { name: "English" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await userEvent.click(switcher.getByRole("button", { name: "English" }));
    expect(router.refresh).not.toHaveBeenCalled();
    await userEvent.click(switcher.getByRole("button", { name: "বাংলা" }));

    expect(document.cookie).toContain("kbbot_language=bn");
    expect(router.refresh).toHaveBeenCalledTimes(1);
  });

  it("goes to the login page, once, when the backend says the login is gone", async () => {
    window.history.replaceState(null, "", "/chat/c1");
    const calls = fakeBackend({
      "GET /api/v1/conversations": () => problem(401, "unauthenticated"),
      "GET /api/v1/conversations/c1": () => problem(401, "unauthenticated"),
    });
    showChat();

    // Both refused: the list (which tries twice) and the conversation.
    await waitFor(() => expect(calls.lists).toHaveLength(2), { timeout: 3000 });
    await waitFor(() =>
      expect(calls.map((call) => call.path)).toContain("/api/v1/conversations/c1"),
    );
    expect(navigation.goToLogin).toHaveBeenCalledOnce();
  });

  it("says who is logged in, and logs out", async () => {
    const calls = fakeBackend({
      "POST /api/auth/logout": () => new Response(null, { status: 204 }),
    });
    showChat();
    const logOut = screen.getByRole("button", { name: "Log out" });
    expect(logOut).toHaveAttribute("title", "Logged in as ana@example.com");

    await userEvent.click(logOut);

    await waitFor(() => expect(navigation.goTo).toHaveBeenCalledWith("/login"));
    expect(calls.map((call) => `${call.method} ${call.path}`)).toContain("POST /api/auth/logout");
  });

  it("stays when logging out fails, and says so", async () => {
    fakeBackend({ "POST /api/auth/logout": () => problem(502, "backend-unavailable") });
    showChat();
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));

    expect(await screen.findByText("Logging out did not work. Please try again.")).toBeVisible();
    expect(navigation.goTo).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Log out" })).toBeEnabled();
  });
});
