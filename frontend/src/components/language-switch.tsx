"use client";

import { useRouter } from "next/navigation";
import { useTransition } from "react";

import { Button } from "@/components/ui/button";
import { useLanguage, useTexts } from "@/lib/i18n/client";
import { LANGUAGE_NAMES, LANGUAGES, type Language, rememberLanguage } from "@/lib/i18n/language";

/**
 * English or Bangla for the interface. The choice goes into a cookie and the server renders
 * the page again; what is on the page, such as an answer being written, stays.
 */
export function LanguageSwitch() {
  const current = useLanguage();
  const texts = useTexts();
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  function choose(language: Language) {
    if (language === current || pending) return;
    rememberLanguage(language);
    startTransition(() => router.refresh());
  }

  return (
    <div
      role="group"
      aria-label={texts.common.language}
      aria-busy={pending || undefined}
      className="flex rounded-lg border p-0.5"
    >
      {LANGUAGES.map((language) => (
        <Button
          key={language}
          variant={language === current ? "secondary" : "ghost"}
          size="xs"
          lang={language}
          aria-pressed={language === current}
          onClick={() => choose(language)}
        >
          {LANGUAGE_NAMES[language]}
        </Button>
      ))}
    </div>
  );
}
