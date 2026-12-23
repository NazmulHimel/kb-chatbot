"use client";

import { useEffect } from "react";

import { onUnauthenticated } from "@/lib/api/identity";
import { goToLogin } from "@/lib/auth/navigation";

/** Goes to the login page (once) when any call says that the login is gone. */
export function useLoginRedirect(): void {
  useEffect(() => {
    let left = false;
    onUnauthenticated(() => {
      if (left) return;
      left = true;
      goToLogin();
    });
    return () => onUnauthenticated(null);
  }, []);
}
