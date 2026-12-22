import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { LanguageSwitch } from "@/components/language-switch";
import { LoginForm } from "@/features/auth/login-form";
import { currentSession } from "@/lib/auth/guard";
import { refreshPath, safeNext } from "@/lib/auth/paths";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].auth.title };
}

/** The way in. Someone still logged in goes straight on to `next`. */
export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const { next: requested } = await searchParams;
  const next = safeNext(typeof requested === "string" ? requested : null);
  const session = await currentSession();
  if (session.kind === "user") redirect(next);
  if (session.kind === "refresh") redirect(refreshPath(next));

  const texts = dictionaries[await getLanguage()];
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-6 p-4">
      <div className="w-full max-w-sm rounded-xl border p-6 shadow-sm">
        <h1 className="text-xl font-semibold">{texts.auth.title}</h1>
        <p className="mt-1 mb-6 text-sm text-muted-foreground">{texts.auth.intro}</p>
        <LoginForm next={next} />
      </div>
      <LanguageSwitch />
    </main>
  );
}
