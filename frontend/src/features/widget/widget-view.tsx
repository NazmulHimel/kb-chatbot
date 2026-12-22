"use client";

import { SquarePenIcon, XIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { ChatPanel } from "@/features/chat/chat-panel";
import { useChat } from "@/features/chat/use-chat";
import { onUnauthenticated, setWidgetTokenSource } from "@/lib/api/identity";
import { LanguageProvider, useTexts } from "@/lib/i18n/client";
import type { Language } from "@/lib/i18n/language";

import { CLOSE, isMessage, OPENED, READY } from "./parent";
import { createWidgetSession, WidgetUnavailable } from "./widget-session";
import { openWidgetStore, type WidgetStore } from "./widget-store";

type Start =
  | { state: "starting" }
  | { state: "ready"; allowShopData: boolean }
  | { state: "unavailable" }
  | { state: "failed" };

/**
 * The chat in a small frame on another site (`public/embed.js` adds it): the same panel as
 * the chat page, one conversation at a time, remembered in the frame's own storage. It starts
 * with a visitor token for its widget key; without one there is no chat.
 */
export function WidgetView({
  parentOrigin,
  widgetKey,
  language,
}: {
  /** The embedding page; null when the widget is opened on its own. */
  parentOrigin: string | null;
  /** The public widget key the page was embedded with; null if it had none or a broken one. */
  widgetKey: string | null;
  /** The language the page asked for; else the visitor's, as on the chat page. */
  language: Language | null;
}) {
  const content = <Widget parentOrigin={parentOrigin} widgetKey={widgetKey} />;
  if (!language) return content;
  return (
    <LanguageProvider language={language}>
      <DocumentLanguage language={language} />
      {content}
    </LanguageProvider>
  );
}

function Widget({
  parentOrigin,
  widgetKey,
}: {
  parentOrigin: string | null;
  widgetKey: string | null;
}) {
  const texts = useTexts();
  const chat = useChat();
  const store = useRef<WidgetStore | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  /** The page opened the frame before the question box was there. */
  const focusWhenReady = useRef(false);
  const [start, setStart] = useState<Start>(
    widgetKey ? { state: "starting" } : { state: "unavailable" },
  );
  const [attempt, setAttempt] = useState(0);

  // Before anything is asked: who this visitor is, a token for them, and the conversation
  // from last time. The site it asks for is the embedding page's, or this one's on its own.
  const { show, startOver, conversationId, loadFailure } = chat;
  useEffect(() => {
    if (!widgetKey) return;
    const opened = openWidgetStore();
    store.current = opened;
    const session = createWidgetSession({
      key: widgetKey,
      origin: parentOrigin ?? window.location.origin,
      visitorId: opened.visitor,
    });
    setWidgetTokenSource(session.token);
    onUnauthenticated(session.invalidate); // the next call asks for a new token
    let current = true;
    session.allowsShopData().then(
      (allowShopData) => {
        if (!current) return;
        setStart({ state: "ready", allowShopData });
        show(opened.conversation());
      },
      (error: unknown) => {
        if (current)
          setStart({ state: error instanceof WidgetUnavailable ? "unavailable" : "failed" });
      },
    );
    return () => {
      current = false;
      setWidgetTokenSource(null);
      onUnauthenticated(null);
    };
  }, [show, widgetKey, parentOrigin, attempt]);

  const ready = start.state === "ready";
  useEffect(() => {
    if (!ready || !focusWhenReady.current) return;
    focusWhenReady.current = false;
    input.current?.focus();
  }, [ready]);

  const retry = useCallback(() => {
    setStart({ state: "starting" });
    setAttempt((count) => count + 1);
  }, []);

  useEffect(() => {
    if (conversationId !== null) store.current?.saveConversation(conversationId);
  }, [conversationId]);

  // A conversation that is gone is forgotten, so the next visit starts a new one.
  const gone = loadFailure?.kind === "reason" && loadFailure.reason === "notFound";
  useEffect(() => {
    if (gone) store.current?.saveConversation(null);
  }, [gone]);

  useEffect(() => {
    if (!parentOrigin) return;
    function onMessage(event: MessageEvent) {
      if (event.source !== window.parent || event.origin !== parentOrigin) return;
      if (!isMessage(event.data, OPENED)) return;
      if (input.current) input.current.focus();
      else focusWhenReady.current = true;
    }
    window.addEventListener("message", onMessage);
    // The page waits for this before it says that the frame is open.
    window.parent.postMessage({ type: READY }, parentOrigin);
    return () => window.removeEventListener("message", onMessage);
  }, [parentOrigin]);

  const newChat = useCallback(() => {
    startOver();
    store.current?.saveConversation(null);
    input.current?.focus();
  }, [startOver]);

  return (
    <div className="flex h-dvh flex-col bg-background">
      <header className="flex h-12 shrink-0 items-center gap-1 border-b pr-1 pl-3">
        <h1 className="truncate text-sm font-semibold">{texts.app.name}</h1>
        <div className="ml-auto flex items-center">
          {start.state === "ready" && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={texts.chat.newChat}
              title={texts.chat.newChat}
              onClick={newChat}
            >
              <SquarePenIcon />
            </Button>
          )}
          {parentOrigin && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={texts.chat.widget.close}
              title={texts.chat.widget.close}
              onClick={() => window.parent.postMessage({ type: CLOSE }, parentOrigin)}
            >
              <XIcon />
            </Button>
          )}
        </div>
      </header>
      {start.state === "ready" ? (
        <ChatPanel
          chat={chat}
          inputRef={input}
          compact
          examples={start.allowShopData ? texts.chat.examples : texts.chat.widget.examples}
        />
      ) : (
        <main className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
          {start.state === "starting" ? (
            <p role="status" className="text-sm text-muted-foreground">
              {texts.chat.widget.starting}
            </p>
          ) : start.state === "unavailable" ? (
            <p>{texts.chat.widget.unavailable}</p>
          ) : (
            <>
              <p role="alert">{texts.chat.widget.failed}</p>
              <Button variant="outline" size="sm" onClick={retry}>
                {texts.chat.retry}
              </Button>
            </>
          )}
        </main>
      )}
    </div>
  );
}

/** The page's language for screen readers, when the embedding page chose one. */
function DocumentLanguage({ language }: { language: Language }) {
  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);
  return null;
}
