"use client";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useTexts } from "@/lib/i18n/client";

import { ProblemText } from "./problem-text";

/** A list with its loading, failed and empty states. A failed refresh keeps what is shown. */
export function Loaded<T>({
  query,
  empty,
  children,
}: {
  query: {
    data: { items: T[] } | undefined;
    isError: boolean;
    error: unknown;
    refetch: () => unknown;
  };
  empty: string;
  children: (items: T[]) => React.ReactNode;
}) {
  const texts = useTexts();
  if (query.data) {
    if (query.data.items.length > 0) return children(query.data.items);
    return <p className="text-sm text-muted-foreground">{empty}</p>;
  }
  if (query.isError) {
    return (
      <div role="alert" className="space-y-2 text-sm">
        <p className="text-destructive">
          <ProblemText error={query.error} refused={texts.admin.errors.generic} />
        </p>
        <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
          {texts.common.tryAgain}
        </Button>
      </div>
    );
  }
  return (
    <div role="status" className="space-y-2">
      <span className="sr-only">{texts.admin.loading}</span>
      <Skeleton className="h-12 w-full" />
      <Skeleton className="h-12 w-full" />
    </div>
  );
}
