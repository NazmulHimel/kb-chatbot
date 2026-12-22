import type { Metadata } from "next";

import { ChatView } from "@/features/chat/chat-view";
import { dictionaries } from "@/lib/i18n/language";
import { getLanguage } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  return { title: dictionaries[await getLanguage()].chat.title };
}

export default function ChatPage() {
  return <ChatView />;
}
