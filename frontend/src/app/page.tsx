import { redirect } from "next/navigation";

/** The chat is the site; the admin panel (step 12) gets its own address. */
export default function HomePage() {
  redirect("/chat");
}
