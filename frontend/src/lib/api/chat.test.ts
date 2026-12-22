import { afterEach, describe, expect, it, vi } from "vitest";

import { type ChatEvent, ChatStreamError, streamChat } from "./chat";
import { setWidgetTokenSource } from "./identity";
import { ApiError } from "./problem";

const encoder = new TextEncoder();

const META = {
  type: "meta",
  conversation_id: "c1",
  message_id: "m1",
  language: "bn",
  route: "rag",
};
const TOKEN = { type: "token", text: "ফেরত" };
const DONE = { type: "done", message_id: "m1", answered: true };

const frame = (data: { type: string }, event = data.type) =>
  `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

/** The backend's body; `open` leaves it running, like a connection the reader has to end. */
function eventStream(
  pieces: string[],
  { open = false, cancel = vi.fn() } = {},
): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const piece of pieces) controller.enqueue(encoder.encode(piece));
      if (!open) controller.close();
    },
    cancel,
  });
}

const SSE_HEADERS = { "content-type": "text/event-stream; charset=utf-8" };

function fakeFetch(response: Response) {
  return vi.fn<typeof fetch>(async () => response);
}

async function collect(events: AsyncIterable<ChatEvent>): Promise<ChatEvent[]> {
  const seen: ChatEvent[] = [];
  for await (const event of events) seen.push(event);
  return seen;
}

afterEach(() => setWidgetTokenSource(null));

describe("streamChat", () => {
  it("posts the question and yields the events up to done", async () => {
    const body = eventStream([frame(META) + frame(TOKEN), frame(TOKEN) + frame(DONE)]);
    const fetch = fakeFetch(new Response(body, { headers: SSE_HEADERS }));

    const events = await collect(
      streamChat({ question: "ফেরত?", conversation_id: "c1" }, { fetch }),
    );

    expect(events).toEqual([META, TOKEN, TOKEN, DONE]);
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe("/api/v1/chat");
    expect(init?.method).toBe("POST");
    expect(new Headers(init?.headers).get("accept")).toBe("text/event-stream");
    expect(JSON.parse(String(init?.body))).toEqual({ question: "ফেরত?", conversation_id: "c1" });
  });

  it("sends the widget's visitor token, once the widget has one", async () => {
    const asks = async () => {
      const fetch = fakeFetch(new Response(eventStream([frame(DONE)]), { headers: SSE_HEADERS }));
      await collect(streamChat({ question: "Hi" }, { fetch }));
      return new Headers(fetch.mock.calls[0]?.[1]?.headers).get("x-kbbot-widget-token");
    };
    expect(await asks()).toBeNull();
    setWidgetTokenSource(async () => "t1");
    expect(await asks()).toBe("t1");
  });

  it("stops reading after the last event", async () => {
    const cancel = vi.fn();
    const error = { type: "error", code: "llm-unavailable", message: "Try again later." };
    const body = eventStream([frame(META) + frame(error) + frame(TOKEN)], { open: true, cancel });

    const events = await collect(
      streamChat(
        { question: "q" },
        { fetch: fakeFetch(new Response(body, { headers: SSE_HEADERS })) },
      ),
    );

    expect(events).toEqual([META, error]);
    expect(cancel).toHaveBeenCalledOnce();
  });

  it("skips events it does not know", async () => {
    const body = eventStream([
      frame(META),
      frame({ type: "progress" }),
      "data: no name\n\n",
      frame(DONE),
    ]);
    const fetch = fakeFetch(new Response(body, { headers: SSE_HEADERS }));
    expect(await collect(streamChat({ question: "q" }, { fetch }))).toEqual([META, DONE]);
  });

  it("throws the problem+json error sent before the stream starts", async () => {
    const problem = {
      type: "urn:kbbot:problem:not-found",
      title: "Not Found",
      status: 404,
      detail: "Conversation 'x' not found",
      request_id: "r1",
    };
    const fetch = fakeFetch(
      Response.json(problem, {
        status: 404,
        headers: { "content-type": "application/problem+json" },
      }),
    );

    const failure = await collect(streamChat({ question: "q" }, { fetch })).catch(
      (e: unknown) => e,
    );

    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({
      status: 404,
      code: "not-found",
      detail: "Conversation 'x' not found",
      requestId: "r1",
    });
  });

  it("names the status when the error has no problem+json body", async () => {
    const fetch = fakeFetch(new Response("<h1>Bad gateway</h1>", { status: 502 }));
    await expect(collect(streamChat({ question: "q" }, { fetch }))).rejects.toMatchObject({
      status: 502,
      code: "http-502",
      detail: undefined,
    });
  });

  it.each([
    ["ends without done or error", [frame(META), frame(TOKEN)], "broken-off"],
    ["sends no JSON", [frame(META), "event: token\ndata: {not json\n\n"], "invalid-event"],
    [
      "sends a wrong shape",
      [frame({ type: "token", text: 7 } as { type: string })],
      "invalid-event",
    ],
    ["names it differently", [frame(TOKEN, "meta")], "invalid-event"],
  ])("fails when the stream %s", async (_case, pieces, problem) => {
    const fetch = fakeFetch(new Response(eventStream(pieces), { headers: SSE_HEADERS }));
    const failure = await collect(streamChat({ question: "q" }, { fetch })).catch(
      (e: unknown) => e,
    );
    expect(failure).toBeInstanceOf(ChatStreamError);
    expect(failure).toHaveProperty("problem", problem);
  });

  it("fails when the answer is not an event stream", async () => {
    const fetch = fakeFetch(Response.json({ ok: true }));
    await expect(collect(streamChat({ question: "q" }, { fetch }))).rejects.toHaveProperty(
      "problem",
      "not-a-stream",
    );
  });

  it("stops when the signal aborts, and reports the stop rather than a failure", async () => {
    // Like the real fetch: aborting errors the body that is being read.
    const fetch = vi.fn<typeof globalThis.fetch>(async (_url, init) => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(frame(META) + frame(TOKEN)));
          init?.signal?.addEventListener("abort", () => controller.error(init.signal?.reason));
        },
      });
      return new Response(body, { headers: SSE_HEADERS });
    });
    const stop = new AbortController();
    const seen: ChatEvent[] = [];

    const failure = await (async () => {
      for await (const event of streamChat({ question: "q" }, { fetch, signal: stop.signal })) {
        seen.push(event);
        if (event.type === "token") stop.abort();
      }
    })().catch((e: unknown) => e);

    expect(seen).toEqual([META, TOKEN]);
    expect(failure).toBeInstanceOf(DOMException);
    expect(failure).toHaveProperty("name", "AbortError");
  });

  it("reports a stop also when the body had already ended without done", async () => {
    const fetch = fakeFetch(new Response(eventStream([frame(META)]), { headers: SSE_HEADERS }));
    const stop = new AbortController();
    const failure = await (async () => {
      for await (const event of streamChat({ question: "q" }, { fetch, signal: stop.signal })) {
        if (event.type === "meta") stop.abort();
      }
    })().catch((e: unknown) => e);
    expect(failure).toHaveProperty("name", "AbortError");
  });
});
