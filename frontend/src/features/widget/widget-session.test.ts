import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/problem";

import { createWidgetSession, WidgetUnavailable } from "./widget-session";

const KEY = "wk_0123456789abcdefghij";
const VISITOR = "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b";
const START = Date.parse("2026-12-23T10:00:00Z");
const MINUTE = 60_000;

function session(token: string, minutes = 30, allowShopData = false): Response {
  return Response.json({
    access_token: token,
    expires_at: new Date(START + minutes * MINUTE).toISOString(),
    allow_shop_data: allowShopData,
  });
}

function setUp(...responses: (() => Response | Promise<Response>)[]) {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => {
    const next = responses.shift();
    if (!next) throw new Error("no more answers");
    return next();
  });
  let now = START;
  const widget = createWidgetSession({
    key: KEY,
    origin: "https://shop.example",
    visitorId: VISITOR,
    fetch,
    now: () => now,
  });
  return { fetch, widget, wait: (minutes: number) => (now += minutes * MINUTE) };
}

describe("createWidgetSession", () => {
  it("asks for a token with the key, the site and the visitor, without any login", async () => {
    const { fetch, widget } = setUp(() => session("t1", 30, true));

    expect(await widget.token()).toBe("t1");
    expect(await widget.allowsShopData()).toBe(true);

    expect(fetch).toHaveBeenCalledOnce();
    const [url, init] = fetch.mock.calls[0] ?? [];
    expect(url).toBe("/api/v1/widget/sessions");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      key: KEY,
      origin: "https://shop.example",
      visitor_id: VISITOR,
    });
    // Present and empty: the forwarding route uses no login cookie for it.
    expect(new Headers(init?.headers).get("x-kbbot-widget-token")).toBe("");
  });

  it("asks once for calls at the same time", async () => {
    const { fetch, widget } = setUp(() => session("t1"));
    expect(await Promise.all([widget.token(), widget.token(), widget.allowsShopData()])).toEqual([
      "t1",
      "t1",
      false,
    ]);
    expect(fetch).toHaveBeenCalledOnce();
  });

  it("renews the token a minute before it expires, once", async () => {
    const { fetch, widget, wait } = setUp(
      () => session("t1"),
      () => session("t2", 60),
    );
    expect(await widget.token()).toBe("t1");
    wait(28);
    expect(await widget.token()).toBe("t1");
    wait(1.5);
    expect(await Promise.all([widget.token(), widget.token()])).toEqual(["t2", "t2"]);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("asks again after the backend refused the token", async () => {
    const { widget } = setUp(
      () => session("t1"),
      () => session("t2"),
    );
    expect(await widget.token()).toBe("t1");
    widget.invalidate();
    expect(await widget.token()).toBe("t2");
  });

  it.each([403, 404, 422])(
    "is unavailable when the key may not be used here (%i)",
    async (status) => {
      const { widget } = setUp(() => Response.json({}, { status }));
      await expect(widget.token()).rejects.toBeInstanceOf(WidgetUnavailable);
    },
  );

  it("fails with the backend's error otherwise, and asks again on the next call", async () => {
    const { fetch, widget } = setUp(
      () =>
        Response.json(
          { type: "urn:kbbot:problem:rate-limited", status: 429 },
          { status: 429, headers: { "content-type": "application/problem+json" } },
        ),
      () => session("t1"),
    );
    const error = await widget.token().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 429, code: "rate-limited" });
    expect(await widget.token()).toBe("t1");
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["no token", { access_token: "", expires_at: "2026-12-23T10:30:00Z", allow_shop_data: false }],
    ["no time", { access_token: "t", expires_at: "soon", allow_shop_data: false }],
    ["no shop flag", { access_token: "t", expires_at: "2026-12-23T10:30:00Z" }],
  ])("refuses an answer with %s", async (_, body) => {
    const { widget } = setUp(() => Response.json(body));
    await expect(widget.token()).rejects.toThrow();
  });
});
