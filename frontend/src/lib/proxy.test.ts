import { describe, expect, it, vi } from "vitest";

import { forward, VISITOR_COOKIE } from "./proxy";

const API = "http://backend.test:8000";
const VISITOR = "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b";
const encoder = new TextEncoder();
const decoder = new TextDecoder();

function fakeBackend(response: () => Response = () => Response.json({ ok: true })) {
  return vi.fn<typeof fetch>(async () => response());
}

function sent(backend: ReturnType<typeof fakeBackend>) {
  const [url, init] = backend.mock.calls[0] ?? [];
  return { url: String(url), init: init ?? {}, headers: new Headers(init?.headers) };
}

function call(path: string[], init: RequestInit & { url?: string } = {}, backend = fakeBackend()) {
  const request = new Request(init.url ?? `http://site.test/api/v1/${path.join("/")}`, init);
  return {
    backend,
    response: forward(request, path, { apiUrl: API, tenant: "acme", fetch: backend }),
  };
}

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

  it("says who is asking itself, and drops what the browser claims", async () => {
    const { backend, response } = call(["chat"], {
      method: "POST",
      body: "{}",
      headers: {
        "content-type": "application/json",
        accept: "text/event-stream",
        "x-request-id": "r1",
        "x-tenant-id": "other-shop",
        "x-user-id": "someone-else",
        authorization: "Bearer stolen",
        cookie: `${VISITOR_COOKIE}=${VISITOR}; kbbot_language=bn`,
      },
    });
    await response;
    expect(Object.fromEntries(sent(backend).headers)).toEqual({
      "content-type": "application/json",
      accept: "text/event-stream",
      "x-request-id": "r1",
      "x-tenant-id": "acme",
      "x-user-id": VISITOR,
    });
  });

  it("gives a new visitor an id in an httpOnly cookie", async () => {
    const { backend, response } = call(["conversations"]);
    const cookie = (await response).headers.get("set-cookie") ?? "";

    const id = sent(backend).headers.get("x-user-id") ?? "";
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(cookie).toBe(
      `${VISITOR_COOKIE}=${id}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax`,
    );
  });

  it("keeps a known visitor, and replaces an id it did not hand out", async () => {
    const known = call(["conversations"], { headers: { cookie: `${VISITOR_COOKIE}=${VISITOR}` } });
    expect((await known.response).headers.has("set-cookie")).toBe(false);

    const forged = call(["conversations"], { headers: { cookie: `${VISITOR_COOKIE}=admin` } });
    expect(sent(forged.backend).headers.get("x-user-id")).not.toBe("admin");
    expect((await forged.response).headers.get("set-cookie")).toMatch(
      /^kbbot_visitor=[0-9a-f-]{36};/,
    );
  });

  it("takes the widget's own visitor id instead of the cookie, and sets no cookie", async () => {
    const widget = "0190a5b2-0000-4e5f-8a9b-0c1d2e3f4a5b";
    const { backend, response } = call(["chat"], {
      method: "POST",
      body: "{}",
      headers: { "x-kbbot-widget-visitor": widget, cookie: `${VISITOR_COOKIE}=${VISITOR}` },
    });
    expect((await response).headers.has("set-cookie")).toBe(false);
    expect(sent(backend).headers.get("x-user-id")).toBe(widget);
    expect(sent(backend).headers.has("x-kbbot-widget-visitor")).toBe(false);
  });

  it("ignores a widget visitor id that is not one", async () => {
    const { backend, response } = call(["conversations"], {
      headers: { "x-kbbot-widget-visitor": "admin", cookie: `${VISITOR_COOKIE}=${VISITOR}` },
    });
    await response;
    expect(sent(backend).headers.get("x-user-id")).toBe(VISITOR);
  });

  it("marks the cookie Secure on https", async () => {
    const { response } = call(["conversations"], { url: "https://site.test/api/v1/conversations" });
    expect((await response).headers.get("set-cookie")).toMatch(/; Secure$/);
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
      { method: "POST", body: "{}", headers: { cookie: `${VISITOR_COOKIE}=${VISITOR}` } },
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
