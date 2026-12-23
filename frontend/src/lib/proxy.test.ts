import { describe, expect, it, vi } from "vitest";

import type { Login } from "./auth/backend";
import { forward } from "./proxy";

const API = "http://backend.test:8000";
const NOW = new Date("2026-12-22T10:00:00Z");
const encoder = new TextEncoder();
const decoder = new TextDecoder();

const RENEWED: Login = {
  accessToken: "access-2",
  accessExpiresAt: new Date("2026-12-22T10:15:00Z"),
  refreshToken: "refresh-2",
  refreshExpiresAt: new Date("2027-01-05T10:00:00Z"),
  user: { id: "u1", email: "ana@example.com", role: "user", tenant_id: "demo" },
};

function fakeBackend(response: () => Response = () => Response.json({ ok: true })) {
  return vi.fn<typeof fetch>(async () => response());
}

function sent(backend: ReturnType<typeof fakeBackend>) {
  const [url, init] = backend.mock.calls[0] ?? [];
  return { url: String(url), init: init ?? {}, headers: new Headers(init?.headers) };
}

function call(
  path: string[],
  init: RequestInit & { url?: string } = {},
  backend = fakeBackend(),
  refresh = vi.fn<(token: string) => Promise<Login | null>>(async () => RENEWED),
) {
  const request = new Request(init.url ?? `http://site.test/api/v1/${path.join("/")}`, init);
  return {
    backend,
    refresh,
    response: forward(request, path, { apiUrl: API, refresh, fetch: backend, now: () => NOW }),
  };
}

const setCookies = (response: Response) => response.headers.getSetCookie();

describe("forward", () => {
  it("calls the same endpoint of the backend, with the query", async () => {
    const { backend, response } = call(["conversations"], {
      url: "http://site.test/api/v1/conversations?limit=5&before=1_a",
    });
    expect((await response).status).toBe(200);
    expect(sent(backend).url).toBe(`${API}/api/v1/conversations?limit=5&before=1_a`);
    expect(sent(backend).init.method).toBe("GET");
  });

  it("keeps decoded segments as one segment each", async () => {
    const { backend, response } = call(["chunks", "a/b?c #ধ"], {
      url: "http://site.test/api/v1/chunks/a%2Fb%3Fc%20%23%E0%A6%A7",
    });
    await response;
    expect(sent(backend).url).toBe(
      `${API}/api/v1/chunks/a%2Fb%3Fc%20%23${encodeURIComponent("ধ")}`,
    );
  });

  it.each([[[".."]], [["documents", "..", "..", "health"]], [["."]]])(
    "refuses %j, which would leave /api/v1",
    async (path) => {
      const { backend, response } = call(path, { url: "http://site.test/api/v1/x" });
      const answer = await response;
      expect(answer.status).toBe(404);
      expect(answer.headers.get("content-type")).toBe("application/problem+json");
      expect(backend).not.toHaveBeenCalled();
    },
  );

  it.each([["login"], ["refresh"], ["logout"]])(
    "does not offer auth/%s, whose answer holds tokens",
    async (endpoint) => {
      const { backend, response } = call(["auth", endpoint], { method: "POST", body: "{}" });
      expect((await response).status).toBe(404);
      expect(backend).not.toHaveBeenCalled();
    },
  );

  it("passes auth/me on, with the login", async () => {
    const { backend, response } = call(["auth", "me"], {
      headers: { cookie: "kbbot_access=access-1" },
    });
    expect((await response).status).toBe(200);
    expect(sent(backend).headers.get("authorization")).toBe("Bearer access-1");
  });

  it("sends the access token from the cookie, and drops what the browser claims", async () => {
    const { backend, refresh, response } = call(["chat"], {
      method: "POST",
      body: "{}",
      headers: {
        "content-type": "application/json",
        accept: "text/event-stream",
        "x-request-id": "r1",
        "x-tenant-id": "other-shop",
        "x-user-id": "someone-else",
        "x-kbbot-widget-visitor": "0190a5b2-0000-4e5f-8a9b-0c1d2e3f4a5b",
        authorization: "Bearer stolen",
        cookie: "kbbot_language=bn; kbbot_access=access-1; kbbot_refresh=refresh-1",
      },
    });
    expect(setCookies(await response)).toEqual([]);
    expect(Object.fromEntries(sent(backend).headers)).toEqual({
      "content-type": "application/json",
      accept: "text/event-stream",
      "x-request-id": "r1",
      authorization: "Bearer access-1",
    });
    expect(refresh).not.toHaveBeenCalled();
  });

  it("passes on the visitor's address for the backend's per-address limits", async () => {
    const { backend, response } = call(["widget", "sessions"], {
      method: "POST",
      body: "{}",
      headers: { "x-forwarded-for": "203.0.113.7, 10.0.0.1" },
    });
    await response;
    expect(sent(backend).headers.get("x-forwarded-for")).toBe("203.0.113.7, 10.0.0.1");
  });

  it.each([["not an address"], ["1.2.3.4; evil"], ["9".repeat(600)]])(
    "drops an X-Forwarded-For of %j",
    async (value) => {
      const { backend, response } = call(["conversations"], {
        headers: { "x-forwarded-for": value },
      });
      await response;
      expect(sent(backend).headers.has("x-forwarded-for")).toBe(false);
    },
  );

  it("sends the widget's visitor token instead, and leaves the login cookies alone", async () => {
    const { backend, refresh, response } = call(
      ["chat"],
      {
        method: "POST",
        body: "{}",
        headers: {
          "x-kbbot-widget-token": "e30.eyJzdWIiOiJ2In0.c2ln-_",
          cookie: "kbbot_access=access-1; kbbot_refresh=refresh-1",
        },
      },
      fakeBackend(() => Response.json({}, { status: 401 })),
    );
    const answer = await response;
    expect(sent(backend).headers.get("authorization")).toBe("Bearer e30.eyJzdWIiOiJ2In0.c2ln-_");
    expect(sent(backend).headers.has("x-kbbot-widget-token")).toBe(false);
    expect(refresh).not.toHaveBeenCalled();
    expect(setCookies(answer)).toEqual([]); // a refused visitor token ends no login
  });

  it.each([
    ["no token yet", ""],
    ["not a token", "Bearer x"],
    ["a token and more", "a.b.c, d.e.f"],
    ["too long", `a.${"b".repeat(4096)}.c`],
  ])("sends no login at all for a widget with %s", async (_, value) => {
    const { backend, refresh, response } = call(["widget", "sessions"], {
      method: "POST",
      body: "{}",
      headers: {
        "x-kbbot-widget-token": value,
        cookie: "kbbot_access=access-1; kbbot_refresh=refresh-1",
      },
    });
    expect(setCookies(await response)).toEqual([]);
    expect(sent(backend).headers.has("authorization")).toBe(false);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("renews an expired login first and stores the new pair", async () => {
    const { backend, refresh, response } = call(["conversations"], {
      headers: { cookie: "kbbot_refresh=refresh-1" },
    });
    const answer = await response;
    expect(refresh).toHaveBeenCalledWith("refresh-1");
    expect(sent(backend).headers.get("authorization")).toBe("Bearer access-2");
    expect(setCookies(answer)).toEqual([
      "kbbot_access=access-2; Path=/; Max-Age=870; HttpOnly; SameSite=Lax",
      "kbbot_refresh=refresh-2; Path=/; Max-Age=1209600; HttpOnly; SameSite=Lax",
    ]);
  });

  it("ends the login when the backend refuses the refresh token", async () => {
    const { backend, response } = call(
      ["conversations"],
      { headers: { cookie: "kbbot_refresh=used" } },
      fakeBackend(() => Response.json({}, { status: 401 })),
      vi.fn(async () => null),
    );
    const answer = await response;
    expect(answer.status).toBe(401);
    expect(sent(backend).headers.has("authorization")).toBe(false);
    expect(setCookies(answer)).toEqual([
      "kbbot_access=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
      "kbbot_refresh=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
    ]);
  });

  it("answers 502 when the refresh cannot reach the backend, and keeps the cookies", async () => {
    const stderr = vi.spyOn(process.stderr, "write").mockReturnValue(true);
    const { backend, response } = call(
      ["conversations"],
      { headers: { cookie: "kbbot_refresh=refresh-1" } },
      fakeBackend(),
      vi.fn(async () => {
        throw new Error("connect ECONNREFUSED");
      }),
    );
    const answer = await response;
    expect(answer.status).toBe(502);
    expect(setCookies(answer)).toEqual([]);
    expect(backend).not.toHaveBeenCalled();
    expect(String(stderr.mock.calls[0]?.[0])).toContain("ECONNREFUSED");
  });

  it("without any login, asks the backend anyway, which decides", async () => {
    const { backend, refresh, response } = call(["health"]);
    expect((await response).status).toBe(200);
    expect(sent(backend).headers.has("authorization")).toBe(false);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("drops an access token the backend refuses, so the next call renews the login", async () => {
    const { response } = call(
      ["conversations"],
      { headers: { cookie: "kbbot_access=old-secret; kbbot_refresh=refresh-1" } },
      fakeBackend(() => Response.json({}, { status: 401 })),
    );
    expect(setCookies(await response)).toEqual([
      "kbbot_access=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
    ]);
  });

  it("keeps a freshly renewed token even if the backend refuses the call", async () => {
    const { response } = call(
      ["conversations"],
      { headers: { cookie: "kbbot_refresh=refresh-1" } },
      fakeBackend(() => Response.json({}, { status: 401 })),
    );
    expect(setCookies(await response)).toHaveLength(2);
    expect(setCookies(await response)[0]).toMatch(/^kbbot_access=access-2;/);
  });

  it("marks the cookies Secure on https", async () => {
    const { response } = call(["conversations"], {
      url: "https://site.test/api/v1/conversations",
      headers: { cookie: "kbbot_refresh=refresh-1" },
    });
    for (const value of setCookies(await response)) expect(value).toMatch(/; Secure$/);
  });

  describe("requests from other sites", () => {
    it.each([
      ["another site", { "sec-fetch-site": "cross-site" }],
      ["an old browser on another site", { origin: "http://evil.test", host: "site.test" }],
    ])("refuses a changing request from %s", async (_name, headers) => {
      const { backend, response } = call(["chat"], {
        method: "POST",
        body: "{}",
        headers: { ...headers, cookie: "kbbot_access=access-1" },
      });
      const answer = await response;
      expect(answer.status).toBe(403);
      expect(await answer.json()).toMatchObject({ type: "urn:kbbot:problem:cross-site-request" });
      expect(backend).not.toHaveBeenCalled();
    });

    it("lets reading requests and this site's own calls through", async () => {
      const read = call(["conversations"], { headers: { "sec-fetch-site": "cross-site" } });
      expect((await read.response).status).toBe(200);
      const own = call(["chat"], {
        method: "POST",
        body: "{}",
        headers: { "sec-fetch-site": "same-origin" },
      });
      expect((await own.response).status).toBe(200);
    });
  });

  it("streams the request body, so an upload is not held in memory", async () => {
    const form = new FormData();
    form.append("file", new Blob(["# Returns\nWithin 7 days."]), "returns.md");
    const { backend, response } = call(["sources", "upload"], { method: "POST", body: form });
    await response;

    const { init, headers } = sent(backend);
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(ReadableStream);
    expect(headers.get("content-type")).toMatch(/^multipart\/form-data; boundary=/);
    const upload = await new Response(init.body, { headers }).formData();
    expect(await (upload.get("file") as File).text()).toBe("# Returns\nWithin 7 days.");
  });

  it("passes the answer on piece by piece, not when it is complete", async () => {
    let backendStream!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        backendStream = controller;
      },
    });
    const backend = fakeBackend(
      () =>
        new Response(body, {
          headers: {
            "content-type": "text/event-stream",
            "cache-control": "no-cache",
            "x-accel-buffering": "no",
          },
        }),
    );
    const { response } = call(["chat"], { method: "POST", body: "{}" }, backend);
    const answer = await response;
    // What the backend says to proxies in between: do not keep and do not buffer this.
    expect(answer.headers.get("cache-control")).toBe("no-cache");
    expect(answer.headers.get("x-accel-buffering")).toBe("no");
    const reader = answer.body!.getReader();

    backendStream.enqueue(encoder.encode("event: meta\n"));
    expect(decoder.decode((await reader.read()).value)).toBe("event: meta\n");
    backendStream.enqueue(encoder.encode("event: token\n"));
    expect(decoder.decode((await reader.read()).value)).toBe("event: token\n");
  });

  it("cancels the backend call when the browser leaves", async () => {
    const browser = new AbortController();
    const { backend, response } = call(["chat"], {
      method: "POST",
      body: "{}",
      signal: browser.signal,
    });
    await response;
    const signal = sent(backend).init.signal;
    expect(signal?.aborted).toBe(false);
    browser.abort();
    expect(signal?.aborted).toBe(true);
  });

  it("cancels the backend's answer when the browser stops reading it", async () => {
    const cancel = vi.fn();
    const backend = fakeBackend(
      () =>
        new Response(new ReadableStream({ cancel }), {
          headers: { "content-type": "text/event-stream" },
        }),
    );
    const { response } = call(["chat"], { method: "POST", body: "{}" }, backend);
    await (await response).body?.cancel();
    expect(cancel).toHaveBeenCalledOnce();
  });

  it("passes errors on with status and safe headers only", async () => {
    const backend = fakeBackend(
      () =>
        new Response('{"type":"urn:kbbot:problem:rate-limited"}', {
          status: 429,
          headers: {
            "content-type": "application/problem+json",
            "retry-after": "30",
            "x-request-id": "r9",
            "set-cookie": "backend=1",
            server: "uvicorn",
          },
        }),
    );
    const { response } = call(
      ["chat"],
      { method: "POST", body: "{}", headers: { cookie: "kbbot_access=access-1" } },
      backend,
    );
    const answer = await response;
    expect(answer.status).toBe(429);
    expect(Object.fromEntries(answer.headers)).toEqual({
      "content-type": "application/problem+json",
      "retry-after": "30",
      "x-request-id": "r9",
    });
    expect(await answer.text()).toBe('{"type":"urn:kbbot:problem:rate-limited"}');
  });

  it("answers 502 problem+json when the backend cannot be reached", async () => {
    const stderr = vi.spyOn(process.stderr, "write").mockReturnValue(true);
    const backend = vi.fn<typeof fetch>(async () => {
      throw new TypeError("fetch failed", { cause: new Error("connect ECONNREFUSED") });
    });
    const { response } = call(["health"], {}, backend);
    const answer = await response;

    expect(answer.status).toBe(502);
    expect(answer.headers.get("content-type")).toBe("application/problem+json");
    expect(await answer.json()).toEqual({
      type: "urn:kbbot:problem:backend-unavailable",
      status: 502,
      detail: "The API server cannot be reached",
    });
    expect(String(stderr.mock.calls[0]?.[0])).toContain("ECONNREFUSED");
  });
});
