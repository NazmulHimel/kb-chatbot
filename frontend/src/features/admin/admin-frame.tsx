"use client";

import {
  ChartColumnIcon,
  CodeXmlIcon,
  DatabaseIcon,
  GraduationCapIcon,
  type LucideIcon,
  MessageSquareIcon,
  MessagesSquareIcon,
  TablePropertiesIcon,
} from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { LanguageSwitch } from "@/components/language-switch";
import { Button } from "@/components/ui/button";
import { useLoginRedirect } from "@/features/auth/use-login-redirect";
import { UserMenu } from "@/features/auth/user-menu";
import { useTexts } from "@/lib/i18n/client";
import type { Dictionary } from "@/lib/i18n/dictionary";

const CONTENT_ID = "content";

/** The pages of the panel. */
const SECTIONS: { href: Route; name: keyof Dictionary["admin"]["sections"]; icon: LucideIcon }[] = [
  { href: "/admin/sources", name: "sources", icon: DatabaseIcon },
  { href: "/admin/knowledge", name: "knowledge", icon: GraduationCapIcon },
  { href: "/admin/schema", name: "schema", icon: TablePropertiesIcon },
  { href: "/admin/insights", name: "insights", icon: ChartColumnIcon },
  { href: "/admin/conversations", name: "conversations", icon: MessagesSquareIcon },
  { href: "/admin/widget", name: "widget", icon: CodeXmlIcon },
];

/** Header and navigation around every admin page. */
export function AdminFrame({ email, children }: { email: string; children: React.ReactNode }) {
  const texts = useTexts();
  const pathname = usePathname();
  useLoginRedirect();

  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href={`#${CONTENT_ID}`}
        className="sr-only rounded-md bg-background px-3 py-2 text-sm font-medium shadow focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:ring-3 focus:ring-ring/50 focus:outline-none"
      >
        {texts.admin.skipToContent}
      </a>
      <header className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
        <p className="truncate font-semibold">{texts.admin.title}</p>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <LanguageSwitch />
          <UserMenu email={email} />
          <Button asChild variant="outline" size="sm">
            <Link href="/chat">
              <MessageSquareIcon aria-hidden />
              <span className="max-sm:sr-only">{texts.admin.toChat}</span>
            </Link>
          </Button>
        </div>
      </header>
      <div className="flex flex-1 flex-col md:flex-row">
        <nav
          aria-label={texts.admin.title}
          className="shrink-0 border-b bg-muted/30 md:w-52 md:border-r md:border-b-0"
        >
          <ul className="flex gap-1 overflow-x-auto p-2 md:flex-col">
            {SECTIONS.map(({ href, name, icon: Icon }) => (
              <li key={href}>
                <Link
                  href={href}
                  aria-current={
                    pathname === href || pathname.startsWith(`${href}/`) ? "page" : undefined
                  }
                  className="flex items-center gap-2 rounded-md px-3 py-2 text-sm whitespace-nowrap outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current=page]:bg-muted aria-[current=page]:font-medium"
                >
                  <Icon aria-hidden className="size-4" />
                  {texts.admin.sections[name]}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <main id={CONTENT_ID} tabIndex={-1} className="min-w-0 flex-1 p-4 outline-none md:p-6">
          <div className="mx-auto w-full max-w-5xl">{children}</div>
        </main>
      </div>
    </div>
  );
}
