"use client";

import { SquarePenIcon, XIcon } from "lucide-react";
import { useCallback, useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { ChatPanel } from "@/features/chat/chat-panel";
import { useChat } from "@/features/chat/use-chat";
import { setWidgetVisitorId } from "@/lib/api/identity";
import { LanguageProvider, useTexts } from "@/lib/i18n/client";
import type { Language } from "@/lib/i18n/language";

import { CLOSE, isMessage, OPENED, READY } from "./parent";
import { openWidgetStore, type WidgetStore } from "./widget-store";

/**
 * The chat in a small frame on another site (`public/embed.js` adds it): the same panel as
 * the chat page, one conversation at a time, remembered in the frame's own storage.
 */
export function WidgetView({
  parentOrigin,
  language,
}: {
  /** The embedding page; null when the widget is opened on its own. */
  parentOrigin: string | null;
  /** The language the page asked for; else the visitor's, as on the chat page. */
  language: Language | null;
}) {
  const content = <Widget parentOrigin={parentOrigin} />;
  if (!language) return content;
  return (
    <LanguageProvider language={language}>
      <DocumentLanguage language={language} />
      {content}
    </LanguageProvider>
  );
}

function Widget({ parentOrigin }: { parentOrigin: string | null }) {
  const texts = useTexts();
  const chat = useChat();
  const store = useRef<WidgetStore | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  // Before anything is asked: who this visitor is, and the conversation from last time.
  const { show, startOver, conversationId, loadFailure } = chat;
  useEffect(() => {
    const opened = openWidgetStore();
    store.current = opened;
    setWidgetVisitorId(opened.visitor);
    show(opened.conversation());
  }, [show]);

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
      if (isMessage(event.data, OPENED)) input.current?.focus();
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
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={texts.chat.newChat}
            title={texts.chat.newChat}
            onClick={newChat}
          >
            <SquarePenIcon />
          </Button>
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
      <ChatPanel chat={chat} inputRef={input} compact />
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
