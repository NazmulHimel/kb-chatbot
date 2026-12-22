import type { Metadata } from "next";

import { parentOrigin } from "@/features/widget/parent";
import { WidgetView } from "@/features/widget/widget-view";
import { dictionaries, isLanguage } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

/**
 * The chat inside the frame that `public/embed.js` adds to other sites. The address carries
 * the embedding page's origin (`parent`), for messages to it, and the language it chose (`lang`).
 * Which sites may embed it is decided with widget keys in step 13.4.
 */
export async function generateMetadata({ searchParams }: PageProps<"/widget">): Promise<Metadata> {
  const { lang } = await searchParams;
  const language = isLanguage(lang) ? lang : await getLanguage();
  return { title: dictionaries[language].chat.title };
}

export default async function WidgetPage({ searchParams }: PageProps<"/widget">) {
  const { lang, parent } = await searchParams;
  return (
    <WidgetView parentOrigin={parentOrigin(parent)} language={isLanguage(lang) ? lang : null} />
  );
}
