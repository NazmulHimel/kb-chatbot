import { describe, expect, it } from "vitest";

import { type ChatEvent, ChatStreamError } from "@/lib/api/chat";
import { ApiError } from "@/lib/api/problem";

import {
  type ChatAction,
  chatReducer,
  type ChatState,
  emptyChat,
  type Exchange,
  exchangesFrom,
  failureOf,
  isBusy,
} from "./chat-state";
import type { components } from "@/lib/api/schema";

type StoredMessage = components["schemas"]["MessageOut"];

const META: ChatEvent = {
  type: "meta",
  conversation_id: "c1",
  message_id: "m1",
  language: "bn",
  route: "rag",
};

function run(...actions: ChatAction[]): ChatState {
  return actions.reduce(chatReducer, emptyChat);
}

const asked: ChatAction = { type: "asked", key: "k1", question: "Returns?" };
const event = (e: ChatEvent): ChatAction => ({ type: "event", key: "k1", event: e });

describe("chatReducer", () => {
  it("builds the answer from its events", () => {
    const sql: ChatEvent = {
      type: "sql",
      sql: "SELECT 1",
      columns: ["n"],
      rows: [[1]],
      truncated: false,
    };
    const citation = { index: 1, title: "Returns", uri: null, chunk_id: "ch1", snippet: "7 days" };
    const state = run(
      asked,
      event(META),
      event(sql),
      event({ type: "token", text: "Within " }),
      event({ type: "token", text: "7 days [1]." }),
      event({ type: "citations", items: [citation] }),
      event({ type: "done", message_id: "m1", answered: true }),
    );

    expect(state.conversationId).toBe("c1");
    expect(state.exchanges).toEqual([
      {
        key: "k1",
        question: "Returns?",
        status: "done",
        saved: true,
        messageId: "m1",
        route: "rag",
        language: "bn",
        text: "Within 7 days [1].",
        sql,
        citations: [citation],
        answered: true,
        failure: null,
        rating: null,
      },
    ]);
    expect(isBusy(state)).toBe(false);
  });

  it("counts the question as saved once the backend says so with `meta`", () => {
    expect(run(asked).exchanges[0]?.saved).toBe(false);
    expect(run(asked, event(META)).exchanges[0]?.saved).toBe(true);
  });

  it("ignores events of an answer that is no longer shown", () => {
    const state = run(asked, { type: "reset" }, event(META), event({ type: "token", text: "x" }));
    expect(state).toEqual(emptyChat);
  });

  it("is busy from the question until the answer ends", () => {
    expect(isBusy(run(asked))).toBe(true);
    expect(isBusy(run(asked, event(META)))).toBe(true);
    expect(run(asked).exchanges[0]?.status).toBe("waiting");
    expect(run(asked, event(META)).exchanges[0]?.status).toBe("streaming");
  });

  it("keeps the backend's words when the answer fails", () => {
    const state = run(
      asked,
      event(META),
      event({ type: "error", code: "llm-unavailable", message: "সহকারী এখন ব্যস্ত।" }),
    );
    expect(state.exchanges[0]).toMatchObject({
      status: "failed",
      failure: { kind: "message", message: "সহকারী এখন ব্যস্ত।" },
    });
  });

  it("keeps the text of a stopped answer, and shows nothing that arrives after the stop", () => {
    const state = run(
      asked,
      event(META),
      event({ type: "token", text: "Within" }),
      { type: "stopped", key: "k1" },
      event({ type: "token", text: " 7 days" }),
      { type: "failed", key: "k1", failure: { kind: "reason", reason: "brokenOff" } },
    );
    expect(state.exchanges[0]).toMatchObject({ status: "stopped", text: "Within", failure: null });
  });

  it("does not turn a finished answer into a stopped one", () => {
    const state = run(
      asked,
      event(META),
      event({ type: "done", message_id: "m1", answered: false }),
      {
        type: "stopped",
        key: "k1",
      },
    );
    expect(state.exchanges[0]?.status).toBe("done");
  });

  it("changes only the exchange it names", () => {
    const state = run(
      asked,
      { type: "asked", key: "k2", question: "Payment?" },
      { type: "rated", key: "k1", rating: "down" },
      { type: "removed", key: "k2" },
    );
    expect(state.exchanges.map((e) => [e.key, e.rating])).toEqual([["k1", "down"]]);
  });

  it("starts over", () => {
    expect(run(asked, event(META), { type: "reset" })).toEqual(emptyChat);
  });
});

describe("opening a conversation", () => {
  const exchange: Exchange = {
    ...run(asked).exchanges[0]!,
    status: "done",
  };

  it("clears the page while it loads, then shows the conversation", () => {
    const loading = run(asked, event(META), { type: "opening", conversationId: "c2" });
    expect(loading).toEqual({ ...emptyChat, conversationId: "c2", loading: true });

    const opened = chatReducer(loading, {
      type: "opened",
      conversationId: "c2",
      exchanges: [exchange],
      olderHidden: true,
    });
    expect(opened).toEqual({
      ...emptyChat,
      conversationId: "c2",
      exchanges: [exchange],
      olderHidden: true,
    });
  });

  it("says why it could not be opened", () => {
    const failure = { kind: "reason", reason: "notFound" } as const;
    const state = run(
      { type: "opening", conversationId: "c2" },
      { type: "openFailed", conversationId: "c2", failure },
    );
    expect(state).toMatchObject({ conversationId: "c2", loading: false, loadFailure: failure });
  });

  it("ignores a conversation that arrives after another one was chosen", () => {
    const failure = { kind: "reason", reason: "offline" } as const;
    const late = run(
      { type: "opening", conversationId: "c1" },
      { type: "opening", conversationId: "c2" },
      { type: "opened", conversationId: "c1", exchanges: [exchange], olderHidden: false },
      { type: "openFailed", conversationId: "c1", failure },
    );
    expect(late).toEqual({ ...emptyChat, conversationId: "c2", loading: true });
    // Nor once it is shown: the same conversation again changes nothing either.
    const shown = run(
      { type: "opening", conversationId: "c2" },
      { type: "opened", conversationId: "c2", exchanges: [], olderHidden: false },
      { type: "opened", conversationId: "c2", exchanges: [exchange], olderHidden: true },
    );
    expect(shown.exchanges).toEqual([]);
  });
});

describe("exchangesFrom", () => {
  function message(fields: Partial<StoredMessage> & Pick<StoredMessage, "id" | "role">) {
    return { content: "", created_at: "2026-12-22T10:00:00Z", citations: [], ...fields };
  }
  const citation = { index: 1, title: "Returns", uri: null, chunk_id: "ch1", snippet: "7 days" };

  it("pairs each question with its answer", () => {
    const exchanges = exchangesFrom([
      message({ id: "u1", role: "user", content: "Returns?" }),
      message({
        id: "a1",
        role: "assistant",
        content: "Within 7 days [1].",
        citations: [citation],
        route: "hybrid",
        language: "bn",
        answered: true,
        sql: "SELECT 1",
        row_count: 3,
        rating: "up",
        error: null,
      }),
    ]);
    expect(exchanges).toEqual([
      {
        key: "u1",
        question: "Returns?",
        status: "done",
        saved: true,
        messageId: "a1",
        route: "hybrid",
        language: "bn",
        text: "Within 7 days [1].",
        sql: { type: "stored", sql: "SELECT 1", rowCount: 3 },
        citations: [citation],
        answered: true,
        failure: null,
        rating: "up",
      },
    ]);
  });

  it("shows stopped, failed and missing answers as such", () => {
    const exchanges = exchangesFrom([
      message({ id: "u1", role: "user", content: "One" }),
      message({ id: "a1", role: "assistant", content: "Part", error: "stopped" }),
      message({ id: "u2", role: "user", content: "Two" }),
      message({ id: "a2", role: "assistant", content: "", error: "llm-unavailable" }),
      message({ id: "u3", role: "user", content: "Three" }),
    ]);
    const incomplete = { kind: "reason", reason: "incomplete" };
    expect(exchanges.map((e) => [e.question, e.status, e.text, e.failure, e.messageId])).toEqual([
      ["One", "stopped", "Part", null, "a1"],
      ["Two", "failed", "", incomplete, "a2"],
      ["Three", "failed", "", incomplete, null],
    ]);
    expect(exchanges.every((e) => e.saved)).toBe(true);
  });

  it("leaves out an answer without its question, and system messages", () => {
    const exchanges = exchangesFrom([
      message({ id: "a0", role: "assistant", content: "Older answer" }),
      message({ id: "s1", role: "system", content: "Note" }),
      message({ id: "u1", role: "user", content: "Question" }),
      message({ id: "a1", role: "assistant", content: "Answer" }),
      message({ id: "a2", role: "assistant", content: "Second answer" }),
    ]);
    expect(exchanges.map((e) => [e.question, e.text])).toEqual([["Question", "Answer"]]);
  });

  it("keeps a missing SQL row count unknown", () => {
    const [exchange] = exchangesFrom([
      message({ id: "u1", role: "user", content: "Count?" }),
      message({ id: "a1", role: "assistant", content: "Ten.", sql: "SELECT 10" }),
    ]);
    expect(exchange?.sql).toEqual({ type: "stored", sql: "SELECT 10", rowCount: null });
    expect(exchange?.route).toBeNull();
    expect(exchange?.rating).toBeNull();
  });
});

describe("failureOf", () => {
  it.each([
    [new ApiError(429, { type: "urn:kbbot:problem:rate-limited" }), "rateLimited"],
    [new ApiError(404, { type: "urn:kbbot:problem:not-found" }), "notFound"],
    [new ApiError(503, { type: "urn:kbbot:problem:llm-unavailable" }), "unavailable"],
    [new ApiError(502, { type: "urn:kbbot:problem:backend-unavailable" }), "unavailable"],
    [new ApiError(500, "<html>"), "unavailable"],
    [new ApiError(422, { type: "urn:kbbot:problem:validation-failed" }), "generic"],
    [new ChatStreamError("broken-off"), "brokenOff"],
    [new ChatStreamError("invalid-event"), "generic"],
    [new TypeError("Failed to fetch"), "offline"],
    [new Error("?"), "generic"],
    [new DOMException("Aborted", "AbortError"), "generic"],
  ])("explains %o as %s", (error, reason) => {
    expect(failureOf(error)).toEqual({ kind: "reason", reason });
  });
});
