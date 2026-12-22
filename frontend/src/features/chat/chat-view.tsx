"use client";

import { SquarePenIcon } from "lucide-react";
import { useCallback, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useTexts } from "@/lib/i18n/client";

import type { Citation } from "./chat-state";
import { Composer } from "./composer";
import { ExchangeView } from "./exchange-view";
import { PassagePanel } from "./passage-panel";
import { useChat } from "./use-chat";

/** Closer to the end than this, the list follows a growing answer. */
const FOLLOW_DISTANCE = 80;

/** The chat page: messages, the question box and the passage panel. */
export function ChatView() {
  const texts = useTexts();
  const chat = useChat();
  const [passage, setPassage] = useState<Citation | null>(null);
  const scroller = useRef<HTMLElement>(null);
  const following = useRef(true);
  const last = chat.exchanges.at(-1);

  // Follows the answer while it grows, unless the reader has scrolled up to read.
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && following.current) element.scrollTop = element.scrollHeight;
  }, [last?.text, last?.status, chat.exchanges.length]);

  const { ask: chatAsk } = chat;
  const ask = useCallback(
    (question: string) => {
      following.current = true;
      void chatAsk(question);
    },
    [chatAsk],
  );

  return (
    <div className="flex h-dvh flex-col">
      <header className="flex h-14 shrink-0 items-center justify-between gap-2 border-b px-4">
        <h1 className="font-semibold">{texts.app.name}</h1>
        <Button variant="outline" size="sm" onClick={chat.startOver}>
          <SquarePenIcon aria-hidden />
          {texts.chat.newChat}
        </Button>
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
          {chat.exchanges.length === 0 ? (
            <EmptyState onAsk={ask} />
          ) : (
            chat.exchanges.map((exchange) => (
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
            ))
          )}
        </div>
      </main>
      <footer className="shrink-0 border-t bg-background">
        <div className="mx-auto max-w-3xl px-4 py-3">
          <Composer busy={chat.busy} onAsk={ask} onStop={chat.stop} />
        </div>
      </footer>
      <PassagePanel citation={passage} onClose={() => setPassage(null)} />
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
