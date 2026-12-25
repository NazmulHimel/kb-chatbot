/**
 * Stands in for `next/navigation` in component tests, which run without Next.js's router.
 * Like the real router, it follows `history.pushState` and `history.replaceState`.
 * Use it with `vi.mock("next/navigation", () => import("../../../tests/next-navigation"))`.
 */
import { useMemo, useSyncExternalStore } from "react";
import { vi } from "vitest";

const listeners = new Set<() => void>();
const notify = () => listeners.forEach((listener) => listener());

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

for (const method of ["pushState", "replaceState"] as const) {
  const original = window.history[method].bind(window.history);
  window.history[method] = (...args: Parameters<History["pushState"]>) => {
    original(...args);
    notify();
  };
}
window.addEventListener("popstate", notify);

/** What `Link` and `router.push` do: a new history entry. */
export function navigate(href: string) {
  window.history.pushState(null, "", href);
}

export const router = {
  push: vi.fn(navigate),
  replace: vi.fn((href: string) => window.history.replaceState(null, "", href)),
  refresh: vi.fn(),
  back: vi.fn(() => window.history.back()),
  forward: vi.fn(),
  prefetch: vi.fn(),
};

export function usePathname(): string {
  return useSyncExternalStore(subscribe, () => window.location.pathname);
}

export function useSearchParams(): URLSearchParams {
  const search = useSyncExternalStore(subscribe, () => window.location.search);
  return useMemo(() => new URLSearchParams(search), [search]);
}

export function useRouter() {
  return router;
}
