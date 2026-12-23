import { redirect } from "next/navigation";

import { requireAdmin } from "@/lib/auth/guard";

/** The panel opens with its first page. */
export default async function AdminPage() {
  if (await requireAdmin("/admin")) redirect("/admin/sources");
  return null; // the layout says that this needs an admin
}
