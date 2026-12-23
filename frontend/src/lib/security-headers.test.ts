import { describe, expect, it } from "vitest";

import nextConfig from "../../next.config";
import { contentSecurityPolicy, newNonce, STATIC_HEADERS } from "./security-headers";

const directives = (policy: string) =>
  Object.fromEntries(
    policy.split("; ").map((part) => {
      const [name = "", ...sources] = part.split(" ");
      return [name, sources.join(" ")];
    }),
  );

describe("contentSecurityPolicy", () => {
  it("lets only this site's scripts with the nonce run, and no frames", () => {
    const policy = directives(contentSecurityPolicy({ nonce: "abc123==" }));
    expect(policy).toEqual({
      "default-src": "'self'",
      "script-src": "'self' 'nonce-abc123==' 'strict-dynamic'",
      "style-src": "'self' 'unsafe-inline'",
      "img-src": "'self' blob: data:",
      "font-src": "'self'",
      "connect-src": "'self'",
      "object-src": "'none'",
      "base-uri": "'self'",
      "form-action": "'self'",
      "frame-ancestors": "'none'",
    });
  });

  it("allows eval only in development", () => {
    const development = directives(contentSecurityPolicy({ nonce: "n", development: true }));
    expect(development["script-src"]).toBe("'self' 'nonce-n' 'strict-dynamic' 'unsafe-eval'");
    expect(contentSecurityPolicy({ nonce: "n" })).not.toContain("unsafe-eval");
  });

  it("takes the frame rule it is given", () => {
    const policy = contentSecurityPolicy({
      nonce: "n",
      frameAncestors: "frame-ancestors https://shop.example",
    });
    expect(directives(policy)["frame-ancestors"]).toBe("https://shop.example");
    expect(policy.match(/frame-ancestors/g)).toHaveLength(1);
  });
});

describe("newNonce", () => {
  it("is 16 random bytes in base64, new every time", () => {
    const nonces = new Set(Array.from({ length: 50 }, newNonce));
    expect(nonces.size).toBe(50);
    for (const nonce of nonces) {
      expect(nonce).toMatch(/^[A-Za-z0-9+/]{22}==$/);
      expect(atob(nonce)).toHaveLength(16);
    }
  });
});

describe("next.config headers", () => {
  it("sends the static headers with every answer", async () => {
    expect(await nextConfig.headers?.()).toEqual([{ source: "/:path*", headers: STATIC_HEADERS }]);
    expect(Object.fromEntries(STATIC_HEADERS.map(({ key, value }) => [key, value]))).toEqual({
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "strict-origin-when-cross-origin",
      "Permissions-Policy":
        "camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()",
    });
  });
});
