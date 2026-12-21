"use client";

import { createContext, use } from "react";

import type { Dictionary } from "./dictionary";
import { dictionaries, type Language } from "./language";

const LanguageContext = createContext<Language | null>(null);

export function LanguageProvider({
  language,
  children,
}: {
  language: Language;
  children: React.ReactNode;
}) {
  return <LanguageContext value={language}>{children}</LanguageContext>;
}

export function useLanguage(): Language {
  const language = use(LanguageContext);
  if (language === null) throw new Error("useLanguage needs a LanguageProvider");
  return language;
}

/** The interface texts in the visitor's language, for client components. */
export function useTexts(): Dictionary {
  return dictionaries[useLanguage()];
}
