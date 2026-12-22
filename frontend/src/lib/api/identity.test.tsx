// A .tsx test so that it runs in the simulated browser: the typed client needs the page's address.
import { afterEach, expect, it, vi } from "vitest";

import { api } from "./client";
import { setWidgetVisitorId } from "./identity";

afterEach(() => setWidgetVisitorId(null));

it("says which widget visitor calls, once the widget has said so", async () => {
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async () =>
    Response.json({ items: [], next: null }),
  );
  vi.stubGlobal("fetch", fetch);

  await api.GET("/api/v1/conversations");
  setWidgetVisitorId("w1");
  await api.GET("/api/v1/conversations");

  const sent = fetch.mock.calls.map(([request]) => request.headers.get("x-kbbot-widget-visitor"));
  expect(sent).toEqual([null, "w1"]);
});
