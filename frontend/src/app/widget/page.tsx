import type { Metadata } from "next";

import { parentOrigin } from "@/features/widget/parent";
import { WidgetView } from "@/features/widget/widget-view";
import { dictionaries, isLanguage } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";
import { isPublicKey } from "@/lib/widget-frame";

/**
 * The chat inside the frame that `public/embed.js` adds to other sites. The address carries
 * the widget key (`key`), the embedding page's origin (`parent`), for messages to it, and the
 * language it chose (`lang`). Only the key's sites may show this page in a frame: `src/proxy.ts`
 * says so to the browser.
 */
export async function generateMetadata({ searchParams }: PageProps<"/widget">): Promise<Metadata> {
  const { lang } = await searchParams;
  const language = isLanguage(lang) ? lang : await getLanguage();
  return { title: dictionaries[language].chat.title };
}

export default async function WidgetPage({ searchParams }: PageProps<"/widget">) {
  const { key, lang, parent } = await searchParams;
  return (
    <WidgetView
      parentOrigin={parentOrigin(parent)}
      widgetKey={isPublicKey(key) ? key : null}
      language={isLanguage(lang) ? lang : null}
    />
  );
}
