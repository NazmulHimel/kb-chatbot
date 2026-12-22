"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { Toaster } from "sonner";

import { LanguageProvider } from "@/lib/i18n/client";
import { dictionaries, type Language } from "@/lib/i18n/language";

export function Providers({
  language,
  children,
}: {
  language: Language;
  children: React.ReactNode;
}) {
  // In state, so that requests on the server never share one visitor's data with another.
  const [queryClient] = useState(
    () => new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 } } }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <LanguageProvider language={language}>{children}</LanguageProvider>
      <Toaster
        position="top-center"
        richColors
        containerAriaLabel={dictionaries[language].common.notifications}
      />
    </QueryClientProvider>
  );
}
