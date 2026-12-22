import { loginPath } from "./paths";

/**
 * Whole-page navigation after logging in or out: the next page starts with nothing of the
 * previous login in memory (cached conversations, a running answer). Its own module, so that
 * component tests can replace it; the simulated browser cannot leave the page.
 */
export function goTo(path: string): void {
  window.location.assign(path);
}

/** To the login page, and back to this page afterwards. */
export function goToLogin(): void {
  goTo(loginPath(`${window.location.pathname}${window.location.search}`));
}
