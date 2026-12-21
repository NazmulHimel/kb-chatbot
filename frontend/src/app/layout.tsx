import "./globals.css";

import type { Metadata } from "next";

import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

import { Providers } from "./providers";

export async function generateMetadata(): Promise<Metadata> {
  const { app } = dictionaries[await getLanguage()];
  return {
    title: { default: app.name, template: `%s · ${app.name}` },
    description: app.description,
  };
}

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const language = await getLanguage();
  return (
    <html lang={language} className="h-full antialiased">
      <body className="flex min-h-full flex-col">
        <Providers language={language}>{children}</Providers>
      </body>
    </html>
  );
}
