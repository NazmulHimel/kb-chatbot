import { z } from "zod";

import { readServerSentEvents } from "@/lib/sse";

import { identityHeaders, noticeResponse } from "./identity";
import { apiError } from "./problem";
import type { components } from "./schema";

type Schemas = components["schemas"];

const citation = z.object({
  index: z.number().int(),
  title: z.string(),
  uri: z.string().nullable(),
  chunk_id: z.string().nullable(),
  snippet: z.string().nullable(),
});

const meta = z.object({
  type: z.literal("meta"),
  conversation_id: z.string(),
  message_id: z.string(),
  language: z.enum(["en", "bn"]),
  route: z.enum(["rag", "sql", "hybrid", "chitchat"]).nullable(),
});
const token = z.object({ type: z.literal("token"), text: z.string() });
const sql = z.object({
  type: z.literal("sql"),
  sql: z.string(),
  columns: z.array(z.string()),
  rows: z.array(z.array(z.union([z.string(), z.number(), z.boolean(), z.null()]))),
  truncated: z.boolean(),
});
const citations = z.object({ type: z.literal("citations"), items: z.array(citation) });
const done = z.object({ type: z.literal("done"), message_id: z.string(), answered: z.boolean() });
const error = z.object({ type: z.literal("error"), code: z.string(), message: z.string() });

/** The generated types do not cover the stream, so its events are checked when they arrive. */
const chatEvent = z.discriminatedUnion("type", [meta, token, sql, citations, done, error]);

/** One event of an answer: `meta` first, then `sql`, `token`s and `citations`, then `done` or `error`. */
export type ChatEvent = z.infer<typeof chatEvent>;
export type ChatRequest = Schemas["ChatRequest"];

// These fail to compile when the backend's events change: run `npm run types:api`, then adapt.
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
const sameAsBackend: [
  Same<z.infer<typeof meta>, Schemas["MetaEvent"]>,
  Same<z.infer<typeof token>, Schemas["TokenEvent"]>,
  Same<z.infer<typeof sql>, Schemas["SqlEvent"]>,
  Same<z.infer<typeof citations>, Schemas["CitationsEvent"]>,
  Same<z.infer<typeof done>, Schemas["DoneEvent"]>,
  Same<z.infer<typeof error>, Schemas["ErrorEvent"]>,
] = [true, true, true, true, true, true];
void sameAsBackend;

const EVENT_NAMES: ReadonlySet<string> = new Set(chatEvent.options.map((o) => o.shape.type.value));

/** Why an answer stream could not be read to its end. */
export type ChatStreamProblem =
  /** The response was not an event stream. */
  | "not-a-stream"
  /** An event did not match its schema. */
  | "invalid-event"
  /** The stream ended without `done` or `error`: the connection broke. */
  | "broken-off";

export class ChatStreamError extends Error {
  constructor(readonly problem: ChatStreamProblem) {
    super(`The answer stream failed: ${problem}`);
    this.name = "ChatStreamError";
  }
}

/**
 * Asks a question and yields the events of the answer, ending after `done` or `error`.
 *
 * Throws `ApiError` if the request is refused before the stream starts (problem+json),
 * {@link ChatStreamError} if the stream is not what the backend promises, and the signal's
 * reason when `signal` aborts: aborting is how the reader stops an answer. Events the page does
 * not know yet are skipped, so the backend can add some without breaking it.
 */
export async function* streamChat(
  request: ChatRequest,
  { signal, fetch = globalThis.fetch }: { signal?: AbortSignal; fetch?: typeof globalThis.fetch },
): AsyncGenerator<ChatEvent, void, undefined> {
  const response = await fetch("/api/v1/chat", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "text/event-stream",
      ...(await identityHeaders()),
    },
    body: JSON.stringify(request),
    signal,
  });
  noticeResponse(response);
  if (!response.ok) throw await apiError(response);
  if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    await response.body?.cancel();
    throw new ChatStreamError("not-a-stream");
  }
  for await (const { event, data } of readServerSentEvents(response.body)) {
    if (!EVENT_NAMES.has(event)) continue;
    const parsed = chatEvent.safeParse(parseJson(data));
    if (!parsed.success || parsed.data.type !== event) throw new ChatStreamError("invalid-event");
    yield parsed.data;
    if (parsed.data.type === "done" || parsed.data.type === "error") return;
  }
  // A stopped reader ends here too: report the stop, not a broken connection.
  signal?.throwIfAborted();
  throw new ChatStreamError("broken-off");
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}
