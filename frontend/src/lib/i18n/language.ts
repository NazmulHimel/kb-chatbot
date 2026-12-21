import { bn } from "./bn";
import type { Dictionary } from "./dictionary";
import { en } from "./en";

/** Same codes as the backend's `language`. */
export const LANGUAGES = ["en", "bn"] as const;
export type Language = (typeof LANGUAGES)[number];

export const LANGUAGE_COOKIE = "kbbot_language";

export const dictionaries: Record<Language, Dictionary> = { en, bn };

export function isLanguage(value: unknown): value is Language {
  return LANGUAGES.some((language) => language === value);
}

/** The visitor's choice; else the first of our languages the browser prefers; else English. */
export function pickLanguage(cookie: string | undefined, acceptLanguage: string | null): Language {
  if (isLanguage(cookie)) return cookie;
  const preferred = (acceptLanguage ?? "")
    .split(",")
    .map((entry) => {
      const [tag = "", ...parameters] = entry.trim().toLowerCase().split(";");
      const quality = parameters.map((p) => p.trim()).find((p) => p.startsWith("q="));
      return { language: tag.split("-")[0], quality: quality ? Number(quality.slice(2)) : 1 };
    })
    .filter(({ quality }) => quality > 0)
    .sort((a, b) => b.quality - a.quality);
  return preferred.map(({ language }) => language).find(isLanguage) ?? "en";
}
