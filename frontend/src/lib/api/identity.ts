/**
 * Who the browser says it is, and what happens when the login is gone.
 *
 * Pages that need a login call {@link onUnauthenticated}; every call to the forwarding route
 * reports its status to {@link noticeResponse}, so a 401 anywhere sends the visitor to the
 * login page instead of showing an error in one corner.
 *
 * The widget runs in an iframe on other sites, where browsers do not send this site's
 * cookies, and its visitors have no login. It gets a short-lived visitor token for its widget
 * key instead (`features/widget/widget-session.ts`) and sends it with every call as
 * {@link WIDGET_TOKEN_HEADER}. The forwarding route then uses that token and no cookies.
 */

export const WIDGET_TOKEN_HEADER = "x-kbbot-widget-token";

/** Gives a valid visitor token, renewing it when needed; throws if there is none. */
export type WidgetTokenSource = () => Promise<string>;

let widgetToken: WidgetTokenSource | null = null;
let unauthenticated: (() => void) | null = null;

/** Called by the widget before its first call; null when it goes away. */
export function setWidgetTokenSource(source: WidgetTokenSource | null): void {
  widgetToken = source;
}

/** Headers to add to every call to the forwarding route. */
export async function identityHeaders(): Promise<Record<string, string>> {
  return widgetToken ? { [WIDGET_TOKEN_HEADER]: await widgetToken() } : {};
}

/** What to do when the backend says there is no login; null to do nothing. */
export function onUnauthenticated(handler: (() => void) | null): void {
  unauthenticated = handler;
}

export function noticeResponse(response: Response): void {
  if (response.status === 401) unauthenticated?.();
}
