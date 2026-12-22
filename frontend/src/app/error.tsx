"use client";

import { useRouter } from "next/navigation";
import { startTransition } from "react";

import { Button } from "@/components/ui/button";
import { useTexts } from "@/lib/i18n/client";

/** A page could not be built, mostly because the API server did not answer. */
export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  const texts = useTexts();
  const router = useRouter();
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-4 p-4" role="alert">
      <p>{texts.common.failed}</p>
      <Button
        variant="outline"
        onClick={() =>
          startTransition(() => {
            router.refresh();
            reset();
          })
        }
      >
        {texts.common.tryAgain}
      </Button>
    </main>
  );
}
