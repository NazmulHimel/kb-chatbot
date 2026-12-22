"use client";

import { useQuery } from "@tanstack/react-query";

import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/problem";
import { useTexts } from "@/lib/i18n/client";

import type { Citation } from "./chat-state";
import { Markdown } from "./markdown";

/** The side panel with the passage behind a citation that is not a web page. */
export function PassagePanel({
  citation,
  onClose,
}: {
  citation: Citation | null;
  onClose: () => void;
}) {
  const texts = useTexts();
  return (
    <Sheet open={citation !== null} onOpenChange={(open) => open || onClose()}>
      <SheetContent
        closeLabel={texts.common.close}
        className="overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-lg"
      >
        {citation && (
          <>
            <SheetHeader className="pr-12">
              <SheetTitle>{citation.title}</SheetTitle>
              <SheetDescription>
                {texts.chat.sourceLabel(citation.index, citation.title)}
              </SheetDescription>
            </SheetHeader>
            <div className="px-4 pb-6">
              <Passage citation={citation} />
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

function Passage({ citation }: { citation: Citation }) {
  const texts = useTexts().chat.passage;
  const chunkId = citation.chunk_id;
  const passage = useQuery({
    queryKey: ["passage", chunkId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/chunks/{chunk_id}", { params: { path: { chunk_id: chunkId ?? "" } } }),
      ),
    enabled: chunkId !== null, // so `?? ""` never runs
    retry: false,
    staleTime: Infinity,
  });

  // No passage behind it, e.g. the shop data, whose snippet is the SQL query: not Markdown.
  if (chunkId === null) {
    return (
      citation.snippet && (
        <pre className="overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
          {citation.snippet}
        </pre>
      )
    );
  }
  if (passage.isPending) {
    return (
      <div className="space-y-2" role="status">
        <span className="sr-only">{texts.loading}</span>
        <Skeleton className="h-4 w-1/2" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-3/4" />
      </div>
    );
  }
  if (passage.data) {
    const { heading_path: headings, text } = passage.data;
    return (
      <div className="space-y-3">
        {headings.length > 0 && (
          <p className="text-xs text-muted-foreground">{headings.join(" › ")}</p>
        )}
        <Markdown text={text} />
      </div>
    );
  }
  // Changed or gone since the answer (404), or not loadable: show what the answer used.
  const changed = passage.error instanceof ApiError && passage.error.status === 404;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">{changed ? texts.changed : texts.failed}</p>
      {citation.snippet && (
        <blockquote className="border-l-2 pl-3">
          <Markdown text={citation.snippet} />
        </blockquote>
      )}
    </div>
  );
}
