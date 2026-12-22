"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useReducer, useRef } from "react";

import { streamChat } from "@/lib/api/chat";
import { api, unwrap } from "@/lib/api/client";

import {
  chatReducer,
  emptyChat,
  type Exchange,
  exchangesFrom,
  failureOf,
  isBusy,
  type Rating,
} from "./chat-state";
import { CONVERSATIONS } from "./conversation-list";

export type Chat = ReturnType<typeof useChat>;

/** How many messages of a reopened conversation are shown; older ones are mentioned. */
const HISTORY_LIMIT = 100;

/**
 * One conversation at a time: open, ask, stop, retry, start over. The backend keeps the
 * history; the list of conversations is refreshed when one starts or gets an answer.
 */
export function useChat() {
  const [state, dispatch] = useReducer(chatReducer, emptyChat);
  const queryClient = useQueryClient();
  const running = useRef<AbortController | null>(null);
  const opening = useRef<AbortController | null>(null);
  /** The conversation on screen or being opened; null for a new chat. */
  const shown = useRef<string | null>(null);
  const busy = isBusy(state);

  const refreshList = useCallback(
    () => void queryClient.invalidateQueries({ queryKey: CONVERSATIONS }),
    [queryClient],
  );

  const leave = useCallback(() => {
    running.current?.abort();
    running.current = null;
    opening.current?.abort();
    opening.current = null;
  }, []);

  const open = useCallback(
    async (conversationId: string) => {
      leave();
      shown.current = conversationId;
      const loading = new AbortController();
      opening.current = loading;
      dispatch({ type: "opening", conversationId });
      try {
        const conversation = await unwrap(
          api.GET("/api/v1/conversations/{conversation_id}", {
            params: { path: { conversation_id: conversationId }, query: { limit: HISTORY_LIMIT } },
            signal: loading.signal,
          }),
        );
        dispatch({
          type: "opened",
          conversationId,
          exchanges: exchangesFrom(conversation.messages),
          olderHidden: conversation.has_more,
        });
      } catch (error) {
        if (!loading.signal.aborted) {
          dispatch({ type: "openFailed", conversationId, failure: failureOf(error) });
        }
      } finally {
        if (opening.current === loading) opening.current = null;
      }
    },
    [leave],
  );

  /** Starts a new chat; an answer still running is stopped. */
  const startOver = useCallback(() => {
    leave();
    shown.current = null;
    dispatch({ type: "reset" });
  }, [leave]);

  /** Shows the conversation in the address, or a new chat; nothing happens if it is shown. */
  const show = useCallback(
    (conversationId: string | null) => {
      if (conversationId === shown.current) return;
      if (conversationId === null) startOver();
      else void open(conversationId);
    },
    [open, startOver],
  );

  const ask = useCallback(
    async (question: string) => {
      if (running.current) return;
      const key = crypto.randomUUID();
      const stop = new AbortController();
      running.current = stop;
      dispatch({ type: "asked", key, question });
      let started = false;
      try {
        const events = streamChat(
          { question, conversation_id: state.conversationId },
          { signal: stop.signal },
        );
        for await (const event of events) {
          if (event.type === "meta") {
            // Before the dispatch, so that the address the page then shows does not reopen it.
            shown.current = event.conversation_id;
            started = true;
            refreshList();
          }
          dispatch({ type: "event", key, event });
        }
      } catch (error) {
        if (stop.signal.aborted) dispatch({ type: "stopped", key });
        else dispatch({ type: "failed", key, failure: failureOf(error) });
      } finally {
        if (running.current === stop) running.current = null;
        if (started) refreshList();
      }
    },
    [state.conversationId, refreshList],
  );

  /** Stops the answer; the backend keeps the text written so far. */
  const stop = useCallback(() => running.current?.abort(), []);

  /** Asks again. A question the backend never received is replaced rather than repeated. */
  const retry = useCallback(
    async (exchange: Exchange) => {
      if (running.current) return;
      if (!exchange.saved) dispatch({ type: "removed", key: exchange.key });
      await ask(exchange.question);
    },
    [ask],
  );

  /** Tries again to open the conversation that could not be opened. */
  const reload = useCallback(() => {
    if (state.conversationId) void open(state.conversationId);
  }, [open, state.conversationId]);

  const rated = useCallback(
    (exchange: Exchange, rating: Rating | null) =>
      dispatch({ type: "rated", key: exchange.key, rating }),
    [],
  );

  // Leaving the page stops the answer. Forgetting what is shown lets a remount open it again.
  useEffect(
    () => () => {
      leave();
      shown.current = null;
    },
    [leave],
  );

  return {
    conversationId: state.conversationId,
    exchanges: state.exchanges,
    loading: state.loading,
    loadFailure: state.loadFailure,
    olderHidden: state.olderHidden,
    busy,
    show,
    ask,
    stop,
    retry,
    reload,
    startOver,
    rated,
  };
}
