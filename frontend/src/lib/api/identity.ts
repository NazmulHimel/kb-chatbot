/**
 * Who the browser says it is, beyond the site's own visitor cookie.
 *
 * The widget runs in an iframe on other sites, where browsers do not send this site's
 * cookies. It keeps its own visitor id in the iframe's storage and sends it with every call
 * as {@link WIDGET_VISITOR_HEADER}; the forwarding route uses it in place of the cookie.
 * Until widget keys (step 13.4) this says no more than the cookie: both are a random id the
 * browser keeps.
 */

export const WIDGET_VISITOR_HEADER = "x-kbbot-widget-visitor";

let widgetVisitor: string | null = null;

/** Called once by the widget, before its first call. */
export function setWidgetVisitorId(id: string | null): void {
  widgetVisitor = id;
}

/** Headers to add to every call to the forwarding route. */
export function identityHeaders(): Record<string, string> {
  return widgetVisitor ? { [WIDGET_VISITOR_HEADER]: widgetVisitor } : {};
}
