import { describe, expect, it } from "vitest";

import { type ChatEvent, ChatStreamError } from "@/lib/api/chat";
import { ApiError } from "@/lib/api/problem";

import {
  type ChatAction,
  chatReducer,
  type ChatState,
  emptyChat,
  failureOf,
  isBusy,
} from "./chat-state";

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
  ])("explains %o as %s", (error, reason) => {
    expect(failureOf(error)).toEqual({ kind: "reason", reason });
  });
});
