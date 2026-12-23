"use client";

import { ApiError } from "@/lib/api/problem";
import { useTexts } from "@/lib/i18n/client";

/**
 * What went wrong, in the reader's language. For a refused input the backend's own reason
 * (English) follows: it names the limit, the file types
 * or what is wrong with a query.
 */
export function ProblemText({ error, refused }: { error: unknown; refused: string }) {
  const texts = useTexts().admin.errors;
  if (!(error instanceof ApiError)) return texts.offline;
  switch (error.status) {
    case 400:
    case 413:
    case 422:
      return (
        <>
          {refused} {error.detail && <span lang="en">{error.detail}</span>}
        </>
      );
    case 429:
      return texts.rateLimited;
    case 502:
    case 503:
    case 504:
      return texts.unavailable;
    default:
      return texts.generic;
  }
}
