import type { Metadata } from "next";

import { KnowledgeView } from "@/features/admin/knowledge-view";
import { KNOWLEDGE_LIMIT } from "@/features/admin/limits";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.sections.knowledge };
}

export default async function KnowledgePage() {
  if (!(await requireAdmin("/admin/knowledge"))) return null;
  const api = await serverApi();
  const params = { query: { status: "pending" as const, limit: KNOWLEDGE_LIMIT } };
  const [answers, examples] = await Promise.all([
    preload(api.GET("/api/v1/admin/verified-answers", { params })),
    preload(api.GET("/api/v1/admin/sql-examples", { params })),
  ]);
  return <KnowledgeView initial={{ answers, examples }} />;
}
