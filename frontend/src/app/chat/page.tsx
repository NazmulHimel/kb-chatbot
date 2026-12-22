import { requireUser } from "@/lib/auth/guard";

/** A new chat; the chat itself is in `layout.tsx`. */
export default async function NewChatPage() {
  await requireUser("/chat");
  return null;
}
