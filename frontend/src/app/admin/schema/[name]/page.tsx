import type { Metadata } from "next";

import { TableView } from "@/features/admin/table-view";
import { preload, serverApi } from "@/lib/api/server";
import { requireAdmin } from "@/lib/auth/guard";

type Props = PageProps<"/admin/schema/[name]">;

/** Next.js hands over this part of the address as it is written there (`%20`). */
async function tableName(params: Props["params"]): Promise<string> {
  const { name } = await params;
  try {
    return decodeURIComponent(name);
  } catch {
    return name; // a lone %: no table is called that, and the page says so
  }
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  return { title: await tableName(params) };
}

export default async function TablePage({ params }: Props) {
  const name = await tableName(params);
  if (!(await requireAdmin(`/admin/schema/${encodeURIComponent(name)}`))) return null;
  const api = await serverApi();
  const card = await preload(
    api.GET("/api/v1/admin/schema/tables/{name}", { params: { path: { name } } }),
  );
  // The key: another table starts without the drafts of this one.
  return <TableView key={name} name={name} initial={card} />;
}
