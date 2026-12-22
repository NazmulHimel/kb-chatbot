import type { ChatEvent } from "@/lib/api/chat";
import { ChatStreamError } from "@/lib/api/chat";
import { ApiError } from "@/lib/api/problem";
import type { components } from "@/lib/api/schema";

export type Citation = components["schemas"]["CitationOut"];
export type Rating = components["schemas"]["Rating"];
type StoredMessage = components["schemas"]["MessageOut"];
type Meta = Extract<ChatEvent, { type: "meta" }>;
export type SqlResult = Extract<ChatEvent, { type: "sql" }>;
/** The query of a reopened answer: the backend keeps it and the row count, not the rows. */
export interface StoredSql {
  type: "stored";
  sql: string;
  rowCount: number | null;
}

/** Why an answer failed, as the page explains it. */
export type FailureReason =
  "rateLimited" | "unavailable" | "offline" | "brokenOff" | "notFound" | "incomplete" | "generic";

export type Failure =
  /** The backend's own words, already in the language of the question. */
  { kind: "message"; message: string } | { kind: "reason"; reason: FailureReason };

export type AnswerStatus = "waiting" | "streaming" | "done" | "stopped" | "failed";

/** One question and its answer, as far as it has arrived. */
export interface Exchange {
  /** Only for React; the backend's ids come with `meta`. */
  key: string;
  question: string;
  status: AnswerStatus;
  /** The backend has saved the question: set by `meta`, and true for a reopened one. */
  saved: boolean;
  /** The answer's id, for feedback. Set by `meta`. */
  messageId: string | null;
  route: Meta["route"];
  /** The language of the question, which the answer is written in. */
  language: Meta["language"] | null;
  /** Markdown, growing with each token. */
  text: string;
  sql: SqlResult | StoredSql | null;
  /** `null` until the `citations` event, which comes after the text. */
  citations: Citation[] | null;
  /** `false` for a refusal or "I don't know". */
  answered: boolean | null;
  failure: Failure | null;
  rating: Rating | null;
}

export interface ChatState {
  conversationId: string | null;
  exchanges: Exchange[];
  /** A conversation is being opened. */
  loading: boolean;
  /** Why it could not be opened. */
  loadFailure: Failure | null;
  /** The conversation has older messages than those shown. */
  olderHidden: boolean;
}

export type ChatAction =
  | { type: "asked"; key: string; question: string }
  | { type: "event"; key: string; event: ChatEvent }
  | { type: "stopped"; key: string }
  | { type: "failed"; key: string; failure: Failure }
  | { type: "removed"; key: string }
  | { type: "rated"; key: string; rating: Rating | null }
  | { type: "reset" }
  | { type: "opening"; conversationId: string }
  | { type: "opened"; conversationId: string; exchanges: Exchange[]; olderHidden: boolean }
  | { type: "openFailed"; conversationId: string; failure: Failure };

export const emptyChat: ChatState = {
  conversationId: null,
  exchanges: [],
  loading: false,
  loadFailure: null,
  olderHidden: false,
};

export function isBusy(state: ChatState): boolean {
  return state.exchanges.some((e) => e.status === "waiting" || e.status === "streaming");
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "asked":
      return {
        ...state,
        exchanges: [...state.exchanges, newExchange(action.key, action.question)],
      };
    case "event": {
      const { event } = action;
      // Late events of an answer that was stopped by leaving its conversation.
      if (!state.exchanges.some((e) => e.key === action.key)) return state;
      const next = update(state, action.key, (exchange) => applyEvent(exchange, event));
      return event.type === "meta" ? { ...next, conversationId: event.conversation_id } : next;
    }
    case "stopped":
      return update(state, action.key, (e) => (isOpen(e) ? { ...e, status: "stopped" } : e));
    case "failed":
      return update(state, action.key, (e) =>
        isOpen(e) ? { ...e, status: "failed", failure: action.failure } : e,
      );
    case "removed":
      return { ...state, exchanges: state.exchanges.filter((e) => e.key !== action.key) };
    case "rated":
      return update(state, action.key, (e) => ({ ...e, rating: action.rating }));
    case "reset":
      return emptyChat;
    case "opening":
      return { ...emptyChat, conversationId: action.conversationId, loading: true };
    case "opened":
      if (!isOpening(state, action.conversationId)) return state;
      return {
        ...state,
        loading: false,
        exchanges: action.exchanges,
        olderHidden: action.olderHidden,
      };
    case "openFailed":
      if (!isOpening(state, action.conversationId)) return state;
      return { ...state, loading: false, loadFailure: action.failure };
  }
}

/** Only the conversation still being opened may arrive; an earlier one came too late. */
function isOpening(state: ChatState, conversationId: string): boolean {
  return state.loading && state.conversationId === conversationId;
}

function newExchange(key: string, question: string): Exchange {
  return {
    key,
    question,
    status: "waiting",
    saved: false,
    messageId: null,
    route: null,
    language: null,
    text: "",
    sql: null,
    citations: null,
    answered: null,
    failure: null,
    rating: null,
  };
}

function applyEvent(exchange: Exchange, event: ChatEvent): Exchange {
  if (!isOpen(exchange)) return exchange; // events after a stop are not shown
  switch (event.type) {
    case "meta":
      return {
        ...exchange,
        status: "streaming",
        saved: true,
        messageId: event.message_id,
        route: event.route,
        language: event.language,
      };
    case "token":
      return { ...exchange, text: exchange.text + event.text };
    case "sql":
      return { ...exchange, sql: event };
    case "citations":
      return { ...exchange, citations: event.items };
    case "done":
      return { ...exchange, status: "done", messageId: event.message_id, answered: event.answered };
    case "error":
      return {
        ...exchange,
        status: "failed",
        failure: { kind: "message", message: event.message },
      };
  }
}

function isOpen(exchange: Exchange): boolean {
  return exchange.status === "waiting" || exchange.status === "streaming";
}

function update(state: ChatState, key: string, change: (e: Exchange) => Exchange): ChatState {
  return { ...state, exchanges: state.exchanges.map((e) => (e.key === key ? change(e) : e)) };
}

/** What to tell the reader about an error thrown while asking. */
export function failureOf(error: unknown): Failure {
  return { kind: "reason", reason: reasonOf(error) };
}

function reasonOf(error: unknown): FailureReason {
  if (error instanceof ApiError) {
    if (error.code === "rate-limited") return "rateLimited";
    if (error.code === "not-found") return "notFound";
    return error.status >= 500 ? "unavailable" : "generic";
  }
  if (error instanceof ChatStreamError) {
    return error.problem === "broken-off" ? "brokenOff" : "generic";
  }
  // What `fetch` throws when the network fails.
  if (error instanceof TypeError) return "offline";
  return "generic";
}

/**
 * A stored conversation as exchanges. Messages come oldest first; each answer follows its
 * question. An answer whose question was cut off by the limit is left out.
 */
export function exchangesFrom(messages: StoredMessage[]): Exchange[] {
  const exchanges: Exchange[] = [];
  let open: Exchange | null = null; // the last question, while it has no answer
  for (const message of messages) {
    if (message.role === "user") {
      open = {
        ...newExchange(message.id, message.content),
        saved: true,
        status: "failed",
        failure: { kind: "reason", reason: "incomplete" },
      };
      exchanges.push(open);
    } else if (message.role === "assistant" && open) {
      exchanges[exchanges.length - 1] = withAnswer(open, message);
      open = null;
    }
  }
  return exchanges;
}

function withAnswer(question: Exchange, answer: StoredMessage): Exchange {
  const stopped = answer.error === "stopped";
  const failed = Boolean(answer.error) && !stopped;
  return {
    ...question,
    status: stopped ? "stopped" : failed ? "failed" : "done",
    failure: failed ? { kind: "reason", reason: "incomplete" } : null,
    messageId: answer.id,
    route: answer.route ?? null,
    language: answer.language ?? null,
    text: answer.content,
    sql: answer.sql
      ? { type: "stored", sql: answer.sql, rowCount: answer.row_count ?? null }
      : null,
    citations: answer.citations,
    answered: answer.answered ?? null,
    rating: answer.rating ?? null,
  };
}
