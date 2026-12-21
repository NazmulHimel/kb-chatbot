import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export default async function HomePage() {
  const { app } = dictionaries[await getLanguage()];
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
      <h1 className="text-3xl font-semibold tracking-tight">{app.name}</h1>
      <p className="max-w-prose text-muted-foreground">{app.description}</p>
    </main>
  );
}
