import type { Metadata } from "next";

import { SchemaView } from "@/features/admin/schema-view";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.sections.schema };
}

export default async function SchemaPage() {
  if (!(await requireAdmin("/admin/schema"))) return null;
  const api = await serverApi();
  return <SchemaView initial={await preload(api.GET("/api/v1/admin/schema/tables"))} />;
}
