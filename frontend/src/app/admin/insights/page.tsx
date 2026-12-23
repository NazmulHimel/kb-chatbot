import type { Metadata } from "next";

import { InsightsView } from "@/features/admin/insights-view";
import { INSIGHTS_DAYS } from "@/features/admin/limits";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.sections.insights };
}

export default async function InsightsPage() {
  if (!(await requireAdmin("/admin/insights"))) return null;
  const api = await serverApi();
  // Not the gap report: it can take a minute, and the page should not wait for it.
  const stats = await preload(
    api.GET("/api/v1/admin/stats", { params: { query: { days: INSIGHTS_DAYS } } }),
  );
  return <InsightsView initial={stats} />;
}
