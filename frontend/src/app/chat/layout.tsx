import type { Metadata } from "next";

import { ChatView } from "@/features/chat/chat-view";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].chat.title };
}

/**
 * The chat lives in the layout, which stays mounted while the address changes between
 * `/chat` and `/chat/<id>`: an answer being written survives the switch to its own address.
 * The pages only make those addresses exist; the view reads the conversation from the address.
 */
export default function ChatLayout({ children }: LayoutProps<"/chat">) {
  return (
    <>
      <ChatView />
      {children}
    </>
  );
}
