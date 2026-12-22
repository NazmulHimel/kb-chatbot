"use client";

import { cn } from "cn";
import { createContext, use } from "react";

import { useTexts } from "@/lib/i18n/client";

import type { Citation } from "./chat-state";

interface CitationContextValue {
  /** `null` while the answer is still streaming: its sources come after the text. */
  citations: Citation[] | null;
  openPassage: (citation: Citation) => void;
}

const CitationContext = createContext<CitationContextValue>({
  citations: null,
  openPassage: () => undefined,
});

export const CitationProvider = CitationContext;

export function isWebAddress(uri: string | null): uri is string {
  return uri !== null && /^https?:\/\//i.test(uri);
}

/** A marker such as `[1, 2]` in the answer: one chip per known source, else the plain text. */
export function CitationMarker({ indexes, text }: { indexes: number[]; text: string }) {
  const { citations } = use(CitationContext);
  if (citations === null) return <span className="text-muted-foreground">{text}</span>;
  return (
    <span className="mx-0.5 inline-flex gap-0.5 align-super">
      {indexes.map((index, position) => {
        const citation = citations.find((c) => c.index === index);
        return citation ? (
          <CitationLink key={position} citation={citation} className={CHIP}>
            {index}
          </CitationLink>
        ) : (
          <span key={position} className="text-xs text-muted-foreground">
            [{index}]
          </span>
        );
      })}
    </span>
  );
}

const CHIP =
  "inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-muted px-1.5 text-[0.7rem] leading-none font-medium no-underline hover:bg-primary hover:text-primary-foreground";

/** The sources under an answer. */
export function SourceList({ citations }: { citations: Citation[] }) {
  const texts = useTexts().chat;
  return (
    <section aria-label={texts.sources} className="space-y-1.5">
      <h3 className="text-xs font-medium text-muted-foreground">{texts.sources}</h3>
      <ol className="flex flex-wrap gap-2">
        {citations.map((citation) => (
          <li key={citation.index}>
            <CitationLink
              citation={citation}
              className="inline-flex max-w-72 items-center gap-1.5 rounded-lg border px-2 py-1 text-xs hover:bg-muted"
            >
              <span className={cn(CHIP, "shrink-0")} aria-hidden>
                {citation.index}
              </span>
              <span className="truncate">{citation.title}</span>
            </CitationLink>
          </li>
        ))}
      </ol>
    </section>
  );
}

/** A web page opens in a new tab; any other source shows its passage in the side panel. */
function CitationLink({
  citation,
  className,
  children,
}: {
  citation: Citation;
  className: string;
  children: React.ReactNode;
}) {
  const { openPassage } = use(CitationContext);
  const label = useTexts().chat.sourceLabel(citation.index, citation.title);
  const focus = "outline-none focus-visible:ring-3 focus-visible:ring-ring/50";
  if (isWebAddress(citation.uri)) {
    return (
      <a
        href={citation.uri}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={label}
        title={label}
        className={cn(className, focus)}
      >
        {children}
      </a>
    );
  }
  return (
    <button
      type="button"
      onClick={() => openPassage(citation)}
      aria-label={label}
      title={label}
      className={cn(className, focus, "cursor-pointer")}
    >
      {children}
    </button>
  );
}
