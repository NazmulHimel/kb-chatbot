import type { Metadata } from "next";

import { ConversationView } from "@/features/admin/conversation-view";
import { MESSAGES_LIMIT } from "@/features/admin/limits";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.conversations.one };
}

export default async function ConversationPage({ params }: PageProps<"/admin/conversations/[id]">) {
  const { id: written } = await params;
  let id = written; // as in the address
  try {
    id = decodeURIComponent(written);
  } catch {
    // a lone %: no conversation has that id, and the page says so
  }
  if (!(await requireAdmin(`/admin/conversations/${encodeURIComponent(id)}`))) return null;
  const api = await serverApi();
  const conversation = await preload(
    api.GET("/api/v1/admin/conversations/{conversation_id}", {
      params: { path: { conversation_id: id }, query: { limit: MESSAGES_LIMIT } },
    }),
  );
  return <ConversationView key={id} id={id} initial={conversation} />;
}
