import type { Metadata } from "next";

import { filterQuery, readFilter, writeFilter } from "@/features/admin/conversation-filter";
import { ConversationsView } from "@/features/admin/conversations-view";
import { CONVERSATIONS_LIMIT } from "@/features/admin/limits";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.sections.conversations };
}

export default async function ConversationsPage({
  searchParams,
}: PageProps<"/admin/conversations">) {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(await searchParams)) {
    if (typeof value === "string") params.set(name, value);
  }
  const filter = readFilter(params);
  if (!(await requireAdmin(`/admin/conversations${writeFilter(filter)}`))) return null;
  const api = await serverApi();
  const page = await preload(
    api.GET("/api/v1/admin/conversations", {
      params: { query: { ...filterQuery(filter), limit: CONVERSATIONS_LIMIT } },
    }),
  );
  return <ConversationsView initial={{ filter, page }} />;
}
