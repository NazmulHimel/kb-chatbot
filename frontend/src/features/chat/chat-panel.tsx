"use client";

import { type Ref, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useTexts } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

import type { AnswerStatus, Citation, Failure } from "./chat-state";
import { Composer } from "./composer";
import { ExchangeView } from "./exchange-view";
import { PassagePanel } from "./passage-panel";
import type { Chat } from "./use-chat";

/** Closer to the end than this, the list follows a growing answer. */
const FOLLOW_DISTANCE = 80;

/**
 * One conversation: its messages, the question box and the passage panel. Shared by the chat
 * page and the widget, which decide which conversation `chat` shows.
 */
export function ChatPanel({
  chat,
  inputRef,
  questionId,
  compact = false,
  examples,
}: {
  chat: Chat;
  inputRef?: Ref<HTMLTextAreaElement>;
  /** The id of the question box, for a link that jumps to it. */
  questionId?: string;
  /** Less space around everything, for the widget. */
  compact?: boolean;
  /** Questions to start with; the chat page's by default. */
  examples?: readonly string[];
}) {
  const texts = useTexts();
  const [passage, setPassage] = useState<Citation | null>(null);
  const scroller = useRef<HTMLElement>(null);
  const following = useRef(true);
  const announcer = useRef<HTMLDivElement>(null);
  const last = chat.exchanges.at(-1);

  // Another conversation starts at its end.
  useEffect(() => {
    following.current = true;
  }, [chat.conversationId]);

  // Follows the answer while it grows, unless the reader has scrolled up to read.
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && following.current) element.scrollTop = element.scrollHeight;
  }, [last?.text, last?.status, chat.exchanges.length, chat.loading]);

  // A screen reader hears the answer once it is complete, not every piece as it arrives.
  const previous = useRef<{ key: string; status: AnswerStatus } | null>(null);
  useEffect(() => {
    const before = previous.current;
    previous.current = last ? { key: last.key, status: last.status } : null;
    const finished =
      last?.status === "done" &&
      before?.key === last.key &&
      (before.status === "waiting" || before.status === "streaming");
    if (!finished || !announcer.current) return;
    const text = scroller.current
      ?.querySelector(`[data-answer="${last.key}"]`)
      ?.textContent?.trim();
    if (!text) return;
    // A new node in the live region is read even when the text is the same as last time.
    const message = document.createElement("p");
    if (last.language) message.lang = last.language;
    message.textContent = text;
    announcer.current.replaceChildren(message);
  }, [last]);

  const { ask: chatAsk } = chat;
  const ask = useCallback(
    (question: string) => {
      following.current = true;
      void chatAsk(question);
    },
    [chatAsk],
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <main
        ref={scroller}
        className="flex-1 overflow-y-auto"
        onScroll={(event) => {
          const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
          following.current = scrollHeight - scrollTop - clientHeight < FOLLOW_DISTANCE;
        }}
      >
        <div
          className={cn(
            "mx-auto flex max-w-3xl flex-col",
            compact ? "gap-6 px-3 py-4" : "gap-8 px-4 py-6",
          )}
        >
          {chat.loading ? (
            <LoadingConversation />
          ) : chat.loadFailure ? (
            <LoadFailed failure={chat.loadFailure} onRetry={chat.reload} />
          ) : chat.exchanges.length === 0 ? (
            <EmptyState onAsk={ask} compact={compact} examples={examples} />
          ) : (
            <>
              {chat.olderHidden && (
                <p className="text-center text-sm text-muted-foreground">
                  {texts.chat.olderHidden}
                </p>
              )}
              {chat.exchanges.map((exchange) => (
                <ExchangeView
                  key={exchange.key}
                  exchange={exchange}
                  canRetry={exchange === last}
                  onRetry={(e) => {
                    following.current = true;
                    void chat.retry(e);
                  }}
                  onRated={chat.rated}
                  onOpenPassage={setPassage}
                />
              ))}
            </>
          )}
        </div>
      </main>
      <footer className="shrink-0 border-t bg-background">
        <div className={cn("mx-auto max-w-3xl", compact ? "px-3 py-2" : "px-4 py-3")}>
          <Composer
            id={questionId}
            inputRef={inputRef}
            busy={chat.busy}
            disabled={chat.loading || chat.loadFailure !== null}
            onAsk={ask}
            onStop={chat.stop}
          />
        </div>
      </footer>
      <div ref={announcer} aria-live="polite" className="sr-only" />
      <PassagePanel citation={passage} onClose={() => setPassage(null)} />
    </div>
  );
}

function LoadingConversation() {
  const texts = useTexts().chat;
  return (
    <div role="status" className="space-y-8">
      <span className="sr-only">{texts.loadingConversation}</span>
      {[0, 1].map((n) => (
        <div key={n} className="space-y-3">
          <Skeleton className="ml-auto h-9 w-1/2 rounded-2xl" />
          <Skeleton className="h-4 w-3/4" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      ))}
    </div>
  );
}

function LoadFailed({ failure, onRetry }: { failure: Failure; onRetry: () => void }) {
  const texts = useTexts().chat;
  const notFound = failure.kind === "reason" && failure.reason === "notFound";
  return (
    <div role="alert" className="flex flex-col items-center gap-3 py-16 text-center">
      <p>{notFound ? texts.errors.notFound : texts.loadFailed}</p>
      {!notFound && (
        <Button variant="outline" size="sm" onClick={onRetry}>
          {texts.retry}
        </Button>
      )}
    </div>
  );
}

function EmptyState({
  onAsk,
  compact,
  examples,
}: {
  onAsk: (question: string) => void;
  compact: boolean;
  examples: readonly string[] | undefined;
}) {
  const texts = useTexts().chat;
  return (
    <div className={cn("flex flex-col items-center gap-4 text-center", compact ? "py-6" : "py-16")}>
      <h2 className={cn("font-semibold tracking-tight", compact ? "text-xl" : "text-2xl")}>
        {texts.emptyTitle}
      </h2>
      <p className="text-muted-foreground">{texts.emptyHint}</p>
      <ul className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:justify-center">
        {(examples ?? texts.examples).map((example) => (
          <li key={example}>
            <Button
              variant="outline"
              className="h-auto py-2 whitespace-normal"
              onClick={() => onAsk(example)}
            >
              {example}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}
