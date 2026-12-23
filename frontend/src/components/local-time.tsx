"use client";

import { useSyncExternalStore } from "react";

import { useLanguage } from "@/lib/i18n/client";

const never = () => () => {};

/** A date and time in the reader's time zone. The server does not know it, so it leaves it out. */
export function LocalTime({ value }: { value: string }) {
  const language = useLanguage();
  const inBrowser = useSyncExternalStore(
    never,
    () => true,
    () => false,
  );
  return (
    <time dateTime={value}>
      {inBrowser &&
        new Intl.DateTimeFormat(language, { dateStyle: "medium", timeStyle: "short" }).format(
          new Date(value),
        )}
    </time>
  );
}
