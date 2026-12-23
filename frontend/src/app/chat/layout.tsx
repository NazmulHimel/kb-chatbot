import type { Metadata } from "next";

import { ChatView } from "@/features/chat/chat-view";
import { currentSession } from "@/lib/auth/guard";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].chat.title };
}

/**
 * The chat lives in the layout, which stays mounted while the address changes between
 * `/chat` and `/chat/<id>`: an answer being written survives the switch to its own address.
 * The pages make those addresses exist and send visitors without a login away; a layout
 * does not know the address to come back to.
 */
export default async function ChatLayout({ children }: LayoutProps<"/chat">) {
  const session = await currentSession();
  return (
    <>
      {session.kind === "user" && (
        <ChatView email={session.user.email} isAdmin={session.user.role === "admin"} />
      )}
      {children}
    </>
  );
}
