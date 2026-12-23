import type { Metadata } from "next";

import { JOBS_LIMIT } from "@/features/admin/limits";
import { SourcesView } from "@/features/admin/sources-view";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.sections.sources };
}

export default async function SourcesPage() {
  if (!(await requireAdmin("/admin/sources"))) return null;
  const api = await serverApi();
  const [sources, jobs] = await Promise.all([
    preload(api.GET("/api/v1/sources")),
    preload(api.GET("/api/v1/jobs", { params: { query: { limit: JOBS_LIMIT } } })),
  ]);
  return <SourcesView initialSources={sources} initialJobs={jobs} />;
}
