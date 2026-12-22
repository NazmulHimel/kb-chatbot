import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type { ChatEvent } from "@/lib/api/chat";

import type { Citation } from "./chat-state";
import { ChatView } from "./chat-view";

// --------------------------------------------------------------------------- a fake backend

type Handler = (request: Request) => Response | Promise<Response>;

interface Call {
  method: string;
  path: string;
  body: unknown;
  signal: AbortSignal;
}

/** Replaces `fetch`: answers like the forwarding route would, and records every call. */
function fakeBackend(routes: Record<string, Handler>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request =
      input instanceof Request ? input : new Request(new URL(String(input), location.origin), init);
    const { pathname } = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.clone().text();
    calls.push({
      method: request.method,
      path: pathname,
      body: text ? JSON.parse(text) : undefined,
      signal: request.signal,
    });
    const handler = routes[`${request.method} ${pathname}`];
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
      <ChatView />
    </Providers>,
  );
  return screen.getByRole("textbox", { name: "Your question" });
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
    expect(screen.getByText("How can I return an item?")).toBeInTheDocument();
    expect(screen.getByText(/Within 7 days/)).toBeInTheDocument();
    // The chip in the text and the entry in the list of sources.
    expect(screen.getAllByRole("button", { name: "Source 1: Returns policy" })).toHaveLength(2);
    expect(screen.getByText("SQL used")).toBeInTheDocument();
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
    expect(await screen.findByText("Hi")).toBeInTheDocument();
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
    expect(await screen.findByText("Within")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Stop" }));

    expect(await screen.findByText("Stopped before the end.")).toBeInTheDocument();
    expect(screen.getByText("Within")).toBeInTheDocument();
    expect(calls[0]?.signal.aborted).toBe(true);
    expect(screen.queryByRole("button", { name: "Helpful" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Again")).toBeInTheDocument();
    // The backend has the first question already, so the page shows it twice as well.
    expect(screen.getAllByText("Returns?")).toHaveLength(2);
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

    expect(await screen.findByText("Now it works")).toBeInTheDocument();
    expect(screen.getAllByText("Returns?")).toHaveLength(1);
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

    expect(await screen.findByText("Fine")).toBeInTheDocument();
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
    expect(await screen.findByText("Thank you for your feedback.")).toBeInTheDocument();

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
    await screen.findByText("Hi");

    await userEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.getByRole("heading", { name: "How can I help?" })).toBeInTheDocument();
    await ask("Hello again");
    await screen.findByText("Hi");
    expect(calls[1]?.body).toEqual({ question: "Hello again", conversation_id: null });
  });
});
