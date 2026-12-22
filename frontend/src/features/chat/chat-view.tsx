"use client";

import { MenuIcon, SquarePenIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { LanguageSwitch } from "@/components/language-switch";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useTexts } from "@/lib/i18n/client";

import type { AnswerStatus, Citation, Failure } from "./chat-state";
import { Composer } from "./composer";
import { chatPath, ConversationList, conversationIdOf } from "./conversation-list";
import { ExchangeView } from "./exchange-view";
import { PassagePanel } from "./passage-panel";
import { useChat } from "./use-chat";

/** Closer to the end than this, the list follows a growing answer. */
const FOLLOW_DISTANCE = 80;
const QUESTION_ID = "question";

/**
 * The chat: the visitor's conversations, the messages of one of them, the question box and
 * the passage panel. The address names the conversation (`/chat/<id>`); a new chat gets its
 * address when the backend has saved the first question.
 */
export function ChatView() {
  const texts = useTexts();
  const chat = useChat();
  const target = conversationIdOf(usePathname());
  const [passage, setPassage] = useState<Citation | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const scroller = useRef<HTMLElement>(null);
  const following = useRef(true);
  const input = useRef<HTMLTextAreaElement>(null);
  const announcer = useRef<HTMLDivElement>(null);
  const last = chat.exchanges.at(-1);

  // The address decides which conversation is shown: a link, Back or a reload.
  const { show } = chat;
  useEffect(() => {
    following.current = true;
    show(target);
  }, [show, target]);

  // A new chat gets its own address once the backend has saved it, without a reload.
  useEffect(() => {
    const id = chat.conversationId;
    if (id !== null && conversationIdOf(window.location.pathname) !== id) {
      window.history.replaceState(null, "", chatPath(id));
    }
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

  const { ask: chatAsk, startOver } = chat;
  const ask = useCallback(
    (question: string) => {
      following.current = true;
      void chatAsk(question);
    },
    [chatAsk],
  );

  const newChat = useCallback(() => {
    following.current = true;
    startOver();
    input.current?.focus();
  }, [startOver]);

  return (
    <div className="flex h-dvh">
      <a
        href={`#${QUESTION_ID}`}
        className="sr-only rounded-md bg-background px-3 py-2 text-sm font-medium shadow focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:ring-3 focus:ring-ring/50 focus:outline-none"
      >
        {texts.chat.skipToQuestion}
      </a>
      <aside className="hidden w-64 shrink-0 flex-col border-r bg-muted/30 md:flex">
        <ConversationList activeId={target} />
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
          <Sheet open={drawerOpen} onOpenChange={setDrawerOpen}>
            <SheetTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="-ml-2 md:hidden"
                aria-label={texts.chat.history.open}
                title={texts.chat.history.open}
              >
                <MenuIcon />
              </Button>
            </SheetTrigger>
            <SheetContent side="left" closeLabel={texts.common.close} className="w-72 gap-0 p-0">
              <SheetHeader className="sr-only">
                <SheetTitle>{texts.chat.history.title}</SheetTitle>
              </SheetHeader>
              <ConversationList activeId={target} onNavigate={() => setDrawerOpen(false)} />
            </SheetContent>
          </Sheet>
          <h1 className="truncate font-semibold">{texts.app.name}</h1>
          <div className="ml-auto flex shrink-0 items-center gap-2">
            <LanguageSwitch />
            <Button asChild variant="outline" size="sm">
              <Link href="/chat" scroll={false} onClick={newChat}>
                <SquarePenIcon aria-hidden />
                <span className="max-sm:sr-only">{texts.chat.newChat}</span>
              </Link>
            </Button>
          </div>
        </header>
        <main
          ref={scroller}
          className="flex-1 overflow-y-auto"
          onScroll={(event) => {
            const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
            following.current = scrollHeight - scrollTop - clientHeight < FOLLOW_DISTANCE;
          }}
        >
          <div className="mx-auto flex max-w-3xl flex-col gap-8 px-4 py-6">
            {chat.loading ? (
              <LoadingConversation />
            ) : chat.loadFailure ? (
              <LoadFailed failure={chat.loadFailure} onRetry={chat.reload} />
            ) : chat.exchanges.length === 0 ? (
              <EmptyState onAsk={ask} />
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
          <div className="mx-auto max-w-3xl px-4 py-3">
            <Composer
              id={QUESTION_ID}
              inputRef={input}
              busy={chat.busy}
              disabled={chat.loading || chat.loadFailure !== null}
              onAsk={ask}
              onStop={chat.stop}
            />
          </div>
        </footer>
      </div>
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

function EmptyState({ onAsk }: { onAsk: (question: string) => void }) {
  const texts = useTexts().chat;
  return (
    <div className="flex flex-col items-center gap-4 py-16 text-center">
      <h2 className="text-2xl font-semibold tracking-tight">{texts.emptyTitle}</h2>
      <p className="text-muted-foreground">{texts.emptyHint}</p>
      <ul className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:justify-center">
        {texts.examples.map((example) => (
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
