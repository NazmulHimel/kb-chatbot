import type { Metadata } from "next";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { UserMenu } from "@/features/auth/user-menu";
import { requireUser } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.title };
}

/**
 * The admin panel; its tools follow in step 12. Only admins see it. Hiding it is for the
 * visitor's sake: the backend refuses every admin call to other users anyway.
 */
export default async function AdminPage() {
  const user = await requireUser("/admin");
  const texts = dictionaries[await getLanguage()];
  const isAdmin = user.role === "admin";
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-4 p-6">
      <header className="flex items-center justify-between gap-4">
        <h1 className="text-xl font-semibold">{texts.admin.title}</h1>
        <UserMenu email={user.email} />
      </header>
      <p
        className={isAdmin ? "text-muted-foreground" : "text-destructive"}
        role={isAdmin ? undefined : "alert"}
      >
        {isAdmin ? texts.admin.empty : texts.admin.needsAdmin}
      </p>
      <div>
        <Button asChild variant="outline" size="sm">
          <Link href="/chat">{texts.admin.toChat}</Link>
        </Button>
      </div>
    </main>
  );
}
