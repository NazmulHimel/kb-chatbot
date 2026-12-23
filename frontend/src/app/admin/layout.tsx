import type { Metadata } from "next";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { AdminFrame } from "@/features/admin/admin-frame";
import { UserMenu } from "@/features/auth/user-menu";
import { currentSession } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.title };
}

/**
 * The frame of the admin panel. Only admins see it. Hiding it is for the visitor's sake: the
 * backend refuses every admin call to other users anyway. The pages send visitors without a
 * login away; a layout does not know the address to come back to.
 */
export default async function AdminLayout({ children }: LayoutProps<"/admin">) {
  const session = await currentSession();
  if (session.kind !== "user") return children;
  const { email, role } = session.user;
  if (role === "admin") return <AdminFrame email={email}>{children}</AdminFrame>;

  const texts = dictionaries[await getLanguage()].admin;
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-4 p-6">
      <header className="flex items-center justify-between gap-4">
        <h1 className="text-xl font-semibold">{texts.title}</h1>
        <UserMenu email={email} />
      </header>
      <p className="text-destructive" role="alert">
        {texts.needsAdmin}
      </p>
      <div>
        <Button asChild variant="outline" size="sm">
          <Link href="/chat">{texts.toChat}</Link>
        </Button>
      </div>
    </main>
  );
}
