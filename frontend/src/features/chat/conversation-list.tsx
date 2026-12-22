"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import type { Route } from "next";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, unwrap } from "@/lib/api/client";
import { useTexts } from "@/lib/i18n/client";

/** The query key of the list; refresh it when a conversation starts or gets an answer. */
export const CONVERSATIONS = ["conversations"] as const;

const PAGE_SIZE = 30;

export function chatPath(conversationId: string | null): Route {
  return conversationId === null
    ? "/chat"
    : (`/chat/${encodeURIComponent(conversationId)}` as Route);
}

/** The conversation in a chat address, or null for a new chat. */
export function conversationIdOf(pathname: string): string | null {
  const match = /^\/chat\/([^/]+)\/?$/.exec(pathname);
  if (!match?.[1]) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return null; // a broken escape; the page shows a new chat
  }
}

/** The visitor's conversations, newest first, as links. */
export function ConversationList({
  activeId,
  onNavigate,
}: {
  activeId: string | null;
  onNavigate?: () => void;
}) {
  const texts = useTexts();
  const history = texts.chat.history;
  const list = useInfiniteQuery({
    queryKey: CONVERSATIONS,
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/api/v1/conversations", {
          params: { query: { limit: PAGE_SIZE, before: pageParam ?? undefined } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next,
  });
  const items = list.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <nav aria-label={history.title} className="flex min-h-0 flex-1 flex-col">
      <h2 className="px-4 pt-4 pb-2 text-xs font-medium text-muted-foreground">{history.title}</h2>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {list.isPending ? (
          <div role="status" className="space-y-2 px-2 py-1">
            <span className="sr-only">{history.loading}</span>
            {[0, 1, 2, 3].map((n) => (
              <Skeleton key={n} className="h-8 w-full" />
            ))}
          </div>
        ) : list.isError && items.length === 0 ? (
          <div className="space-y-2 px-2 text-sm">
            <p className="text-muted-foreground">{history.failed}</p>
            <Button variant="outline" size="sm" onClick={() => void list.refetch()}>
              {texts.chat.retry}
            </Button>
          </div>
        ) : items.length === 0 ? (
          <p className="px-2 text-sm text-muted-foreground">{history.empty}</p>
        ) : (
          <ul className="space-y-0.5">
            {items.map((conversation) => (
              <li key={conversation.id}>
                <Link
                  href={chatPath(conversation.id)}
                  aria-current={conversation.id === activeId ? "page" : undefined}
                  title={conversation.title ?? undefined}
                  dir="auto"
                  onClick={onNavigate}
                  className="block truncate rounded-md px-2 py-2 text-sm outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current=page]:bg-muted aria-[current=page]:font-medium"
                >
                  {conversation.title ?? history.untitled}
                </Link>
              </li>
            ))}
          </ul>
        )}
        {list.hasNextPage && (
          <Button
            variant="ghost"
            size="sm"
            className="mt-2 w-full"
            disabled={list.isFetchingNextPage}
            onClick={() => void list.fetchNextPage()}
          >
            {history.more}
          </Button>
        )}
      </div>
    </nav>
  );
}
