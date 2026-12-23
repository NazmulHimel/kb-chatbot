import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { config, proxy } from "./proxy";

const KEY = "wk_abcdefghijklmnop1234";

function nonceOf(policy: string | null): string {
  const match = /'nonce-([^']+)'/.exec(policy ?? "");
  if (!match?.[1]) throw new Error(`no nonce in ${policy}`);
  return match[1];
}

/** What Next passes on to the page: the request headers the proxy set. */
function forwardedRequestHeader(response: Response, name: string): string | null {
  return response.headers.get(`x-middleware-request-${name}`);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("proxy", () => {
  it("gives every page a policy with a new nonce, for the browser and for Next", async () => {
    const first = await proxy(new NextRequest("http://site.test/login"));
    const second = await proxy(new NextRequest("http://site.test/login"));
    const policy = first.headers.get("content-security-policy");

    expect(policy).toContain("script-src 'self' 'nonce-");
    expect(policy).toContain("frame-ancestors 'none'");
    expect(policy).not.toContain("unsafe-eval"); // only for the development server
    expect(forwardedRequestHeader(first, "content-security-policy")).toBe(policy);
    expect(nonceOf(policy)).not.toBe(nonceOf(second.headers.get("content-security-policy")));
    expect(first.headers.get("x-frame-options")).toBe("DENY");
  });

  it("lets the widget's sites frame the widget page", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(async () =>
      Response.json({ allowed_origins: ["https://shop.example"] }),
    );
    vi.stubGlobal("fetch", fetch);
    const response = await proxy(new NextRequest(`http://site.test/widget?key=${KEY}`));

    const policy = response.headers.get("content-security-policy");
    expect(policy).toContain("frame-ancestors https://shop.example");
    expect(policy).toContain("'nonce-");
    expect(response.headers.has("x-frame-options")).toBe(false);
    expect(String(fetch.mock.calls[0]?.[0])).toContain(`/api/v1/widget/keys/${KEY}`);
  });

  it("frames the widget page nowhere without a valid key", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal("fetch", fetch);
    const response = await proxy(new NextRequest("http://site.test/widget?key=nope"));
    expect(response.headers.get("content-security-policy")).toContain("frame-ancestors 'none'");
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([
    ["/", true],
    ["/login", true],
    ["/widget", true],
    ["/admin/sources", true],
    ["/apiary", true],
    ["/api/v1/chat", false],
    ["/api/auth/login", false],
    ["/_next/static/chunks/main.js", false],
    ["/_next/image", false],
    ["/favicon.ico", false],
    ["/embed.js", false],
    ["/widget-demo.html", false],
  ])("runs for %s: %s", (path, runs) => {
    const source = config.matcher[0]?.source ?? "";
    const pattern = new RegExp(`^${source}$`); // the matcher source is a regex here
    expect(pattern.test(path)).toBe(runs);
  });
});
