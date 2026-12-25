import type { Metadata } from "next";

import { WidgetKeysView } from "@/features/admin/widget-keys-view";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].admin.sections.widget };
}

export default async function WidgetKeysPage() {
  if (!(await requireAdmin("/admin/widget"))) return null;
  const api = await serverApi();
  return <WidgetKeysView initial={await preload(api.GET("/api/v1/admin/widget-keys"))} />;
}
