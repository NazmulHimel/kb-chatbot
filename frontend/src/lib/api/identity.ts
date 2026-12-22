/**
 * Who the browser says it is, and what happens when the login is gone.
 *
 * Pages that need a login call {@link onUnauthenticated}; every call to the forwarding route
 * reports its status to {@link noticeResponse}, so a 401 anywhere sends the visitor to the
 * login page instead of showing an error in one corner.
 *
 * The widget runs in an iframe on other sites, where browsers do not send this site's
 * cookies. It keeps its own visitor id in the iframe's storage and sends it with every call
 * as {@link WIDGET_VISITOR_HEADER}. The forwarding route ignores it since login (13.3); widget
 * keys (13.4) turn it into a visitor token.
 */

export const WIDGET_VISITOR_HEADER = "x-kbbot-widget-visitor";

let widgetVisitor: string | null = null;
let unauthenticated: (() => void) | null = null;

/** Called once by the widget, before its first call. */
export function setWidgetVisitorId(id: string | null): void {
  widgetVisitor = id;
}

/** Headers to add to every call to the forwarding route. */
export function identityHeaders(): Record<string, string> {
  return widgetVisitor ? { [WIDGET_VISITOR_HEADER]: widgetVisitor } : {};
}

/** What to do when the backend says there is no login; null to do nothing. */
export function onUnauthenticated(handler: (() => void) | null): void {
  unauthenticated = handler;
}

export function noticeResponse(response: Response): void {
  if (response.status === 401) unauthenticated?.();
}
