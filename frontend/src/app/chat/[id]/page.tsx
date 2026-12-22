import { requireUser } from "@/lib/auth/guard";

/** A saved conversation; the chat in `layout.tsx` opens it from the address. */
export default async function ConversationPage({ params }: PageProps<"/chat/[id]">) {
  const { id } = await params;
  await requireUser(`/chat/${encodeURIComponent(id)}`);
  return null;
}
