"use client";

import { RotateCcwIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useTexts } from "@/lib/i18n/client";

import type { Citation, Exchange, Failure, Rating } from "./chat-state";
import { CitationProvider, SourceList } from "./citations";
import { Feedback } from "./feedback";
import { Markdown } from "./markdown";
import { SqlBlock } from "./sql-block";

/** A question and its answer, in whatever state the answer is. */
export function ExchangeView({
  exchange,
  canRetry,
  onRetry,
  onRated,
  onOpenPassage,
}: {
  exchange: Exchange;
  canRetry: boolean;
  onRetry: (exchange: Exchange) => void;
  onRated: (exchange: Exchange, rating: Rating | null) => void;
  onOpenPassage: (citation: Citation) => void;
}) {
  const texts = useTexts().chat;
  const { status, text, sql, citations, failure, messageId } = exchange;
  const open = status === "waiting" || status === "streaming";
  const waiting = open && text === "";

  return (
    <article className="space-y-3">
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl bg-primary px-4 py-2 break-words whitespace-pre-wrap text-primary-foreground">
          <span className="sr-only">{texts.you}: </span>
          {exchange.question}
        </p>
      </div>
      <div className="space-y-3" lang={exchange.language ?? undefined} aria-busy={open}>
        <span className="sr-only">{texts.assistant}:</span>
        {waiting && (
          <div className="space-y-2" role="status">
            <span className="sr-only">{texts.thinking}</span>
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        )}
        {text && (
          <CitationProvider value={{ citations, openPassage: onOpenPassage }}>
            {/* The chat view reads the finished text from here for screen readers. */}
            <div data-answer={exchange.key}>
              <Markdown text={text} citations />
            </div>
          </CitationProvider>
        )}
        {sql && <SqlBlock result={sql} />}
        {citations && citations.length > 0 && (
          <CitationProvider value={{ citations, openPassage: onOpenPassage }}>
            <SourceList citations={citations} />
          </CitationProvider>
        )}
        {(status === "stopped" || status === "failed") && (
          <div
            role={status === "failed" ? "alert" : undefined}
            className={
              status === "failed"
                ? "flex flex-wrap items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm"
                : "flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
            }
          >
            <span>{status === "stopped" ? texts.stopped : <FailureText failure={failure} />}</span>
            {canRetry && (
              <Button variant="outline" size="sm" onClick={() => onRetry(exchange)}>
                <RotateCcwIcon aria-hidden />
                {texts.retry}
              </Button>
            )}
          </div>
        )}
        {status === "done" && messageId && (
          <Feedback
            messageId={messageId}
            rating={exchange.rating}
            onRated={(rating) => onRated(exchange, rating)}
          />
        )}
      </div>
    </article>
  );
}

function FailureText({ failure }: { failure: Failure | null }) {
  const errors = useTexts().chat.errors;
  if (failure?.kind === "message") return failure.message;
  return errors[failure?.reason ?? "generic"];
}
