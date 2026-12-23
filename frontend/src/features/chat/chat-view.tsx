"use client";

import { MenuIcon, SettingsIcon, SquarePenIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { LanguageSwitch } from "@/components/language-switch";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { useLoginRedirect } from "@/features/auth/use-login-redirect";
import { UserMenu } from "@/features/auth/user-menu";
import { useTexts } from "@/lib/i18n/client";

import { ChatPanel } from "./chat-panel";
import { chatPath, ConversationList, conversationIdOf } from "./conversation-list";
import { useChat } from "./use-chat";

const QUESTION_ID = "question";

/**
 * The chat page: the user's conversations beside one of them. The address names the
 * conversation (`/chat/<id>`); a new chat gets its address when the backend has saved the
 * first question. When the backend says the login is gone, the page goes to the login page,
 * which comes back here afterwards.
 */
export function ChatView({ email, isAdmin = false }: { email: string; isAdmin?: boolean }) {
  const texts = useTexts();
  const chat = useChat();
  const target = conversationIdOf(usePathname());
  const [drawerOpen, setDrawerOpen] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  useLoginRedirect();

  // The address decides which conversation is shown: a link, Back or a reload.
  const { show } = chat;
  useEffect(() => show(target), [show, target]);

  // A new chat gets its own address once the backend has saved it, without a reload.
  useEffect(() => {
    const id = chat.conversationId;
    if (id !== null && conversationIdOf(window.location.pathname) !== id) {
      window.history.replaceState(null, "", chatPath(id));
    }
  }, [chat.conversationId]);

  const { startOver } = chat;
  const newChat = useCallback(() => {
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
            {isAdmin && (
              <Button asChild variant="ghost" size="sm" title={texts.admin.title}>
                <Link href="/admin">
                  <SettingsIcon aria-hidden />
                  <span className="max-lg:sr-only">{texts.admin.title}</span>
                </Link>
              </Button>
            )}
            <UserMenu email={email} />
            <Button asChild variant="outline" size="sm">
              <Link href="/chat" scroll={false} onClick={newChat}>
                <SquarePenIcon aria-hidden />
                <span className="max-sm:sr-only">{texts.chat.newChat}</span>
              </Link>
            </Button>
          </div>
        </header>
        <ChatPanel chat={chat} inputRef={input} questionId={QUESTION_ID} />
      </div>
    </div>
  );
}
