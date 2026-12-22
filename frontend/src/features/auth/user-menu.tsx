"use client";

import { LogOutIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { goTo } from "@/lib/auth/navigation";
import { useTexts } from "@/lib/i18n/client";

/** Who is logged in, and the way out. */
export function UserMenu({ email }: { email: string }) {
  const texts = useTexts();
  const [pending, setPending] = useState(false);

  async function logOut() {
    setPending(true);
    try {
      const response = await fetch("/api/auth/logout", { method: "POST" });
      if (response.ok) {
        goTo("/login");
        return;
      }
    } catch {
      // Below: the cookies are still there, so the login is too.
    }
    toast.error(texts.auth.logOutFailed);
    setPending(false);
  }

  return (
    <div className="flex min-w-0 items-center gap-2">
      <span
        className="hidden max-w-48 truncate text-sm text-muted-foreground lg:inline"
        title={email}
      >
        {texts.auth.signedInAs(email)}
      </span>
      <Button
        variant="ghost"
        size="sm"
        onClick={logOut}
        disabled={pending}
        aria-busy={pending || undefined}
        title={texts.auth.signedInAs(email)}
      >
        <LogOutIcon aria-hidden />
        <span className="max-sm:sr-only">{texts.auth.logOut}</span>
      </Button>
    </div>
  );
}
