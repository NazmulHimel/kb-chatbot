"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";

import { streamChat } from "@/lib/api/chat";

import {
  chatReducer,
  emptyChat,
  type Exchange,
  failureOf,
  isBusy,
  type Rating,
} from "./chat-state";

/** One conversation: ask, stop, retry, start over. The backend keeps the history. */
export function useChat() {
  const [state, dispatch] = useReducer(chatReducer, emptyChat);
  const running = useRef<AbortController | null>(null);
  const busy = isBusy(state);

  const ask = useCallback(
    async (question: string) => {
      if (running.current) return;
      const key = crypto.randomUUID();
      const stop = new AbortController();
      running.current = stop;
      dispatch({ type: "asked", key, question });
      try {
        const events = streamChat(
          { question, conversation_id: state.conversationId },
          { signal: stop.signal },
        );
        for await (const event of events) dispatch({ type: "event", key, event });
      } catch (error) {
        if (stop.signal.aborted) dispatch({ type: "stopped", key });
        else dispatch({ type: "failed", key, failure: failureOf(error) });
      } finally {
        if (running.current === stop) running.current = null;
      }
    },
    [state.conversationId],
  );

  /** Stops the answer; the backend keeps the text written so far. */
  const stop = useCallback(() => running.current?.abort(), []);

  /** Asks again. A question the backend never received is replaced rather than repeated. */
  const retry = useCallback(
    async (exchange: Exchange) => {
      if (running.current) return;
      if (exchange.messageId === null) dispatch({ type: "removed", key: exchange.key });
      await ask(exchange.question);
    },
    [ask],
  );

  const startOver = useCallback(() => {
    running.current?.abort();
    running.current = null;
    dispatch({ type: "reset" });
  }, []);

  const rated = useCallback(
    (exchange: Exchange, rating: Rating | null) =>
      dispatch({ type: "rated", key: exchange.key, rating }),
    [],
  );

  // Leaving the page stops the answer.
  useEffect(() => () => running.current?.abort(), []);

  return { exchanges: state.exchanges, busy, ask, stop, retry, startOver, rated };
}
