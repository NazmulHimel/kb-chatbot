// A .tsx test so that it runs in the simulated browser: the typed client needs the page's address.
import { afterEach, expect, it, vi } from "vitest";

import { api } from "./client";
import { streamChat } from "./chat";
import { onUnauthenticated, setWidgetTokenSource } from "./identity";

afterEach(() => setWidgetTokenSource(null));

it("sends the widget's visitor token, asked for at every call", async () => {
  const fetch = vi.fn<(request: Request) => Promise<Response>>(async () =>
    Response.json({ items: [], next: null }),
  );
  vi.stubGlobal("fetch", fetch);
  const tokens = ["t1", "t2"];

  await api.GET("/api/v1/conversations");
  setWidgetTokenSource(async () => tokens.shift() ?? "none");
  await api.GET("/api/v1/conversations");
  await api.GET("/api/v1/conversations");

  const sent = fetch.mock.calls.map(([request]) => request.headers.get("x-kbbot-widget-token"));
  expect(sent).toEqual([null, "t1", "t2"]);
});

it("makes no call when the widget has no token", async () => {
  const fetch = vi.fn(async () => Response.json({ items: [], next: null }));
  vi.stubGlobal("fetch", fetch);
  setWidgetTokenSource(async () => {
    throw new Error("no session");
  });

  await expect(api.GET("/api/v1/conversations")).rejects.toThrow("no session");
  await expect(streamChat({ question: "Hi?" }, { fetch }).next()).rejects.toThrow("no session");
  expect(fetch).not.toHaveBeenCalled();
});

it("reports a lost login from typed calls and from the answer stream", async () => {
  const handler = vi.fn();
  const unauthenticated = () =>
    Response.json(
      { type: "urn:kbbot:problem:unauthenticated", status: 401 },
      { status: 401, headers: { "content-type": "application/problem+json" } },
    );
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => unauthenticated()),
  );

  await api.GET("/api/v1/conversations");
  expect(handler).not.toHaveBeenCalled();

  onUnauthenticated(handler);
  try {
    await api.GET("/api/v1/conversations");
    await expect(
      streamChat({ question: "Hi?" }, { fetch: async () => unauthenticated() }).next(),
    ).rejects.toMatchObject({ status: 401, code: "unauthenticated" });
    expect(handler).toHaveBeenCalledTimes(2);

    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ items: [], next: null })),
    );
    await api.GET("/api/v1/conversations");
    expect(handler).toHaveBeenCalledTimes(2);
  } finally {
    onUnauthenticated(null);
  }
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => unauthenticated()),
  );
  await api.GET("/api/v1/conversations");
  expect(handler).toHaveBeenCalledTimes(2);
});
