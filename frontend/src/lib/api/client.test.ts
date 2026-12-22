import createClient from "openapi-fetch";
import { describe, expect, it, vi } from "vitest";

import { unwrap } from "./client";
import { ApiError } from "./problem";
import type { paths } from "./schema";

function clientAnswering(response: Response) {
  const fetch = vi.fn(async () => response);
  return createClient<paths>({ baseUrl: "http://site.test", fetch });
}

describe("unwrap", () => {
  it("returns the data of a successful call", async () => {
    const page = { items: [], next: null };
    const client = clientAnswering(Response.json(page));
    await expect(unwrap(client.GET("/api/v1/conversations"))).resolves.toEqual(page);
  });

  it("throws an ApiError with the backend's code", async () => {
    const client = clientAnswering(
      Response.json(
        { type: "urn:kbbot:problem:not-found", status: 404, detail: "Passage 'x' not found" },
        { status: 404, headers: { "content-type": "application/problem+json" } },
      ),
    );
    const call = unwrap(
      client.GET("/api/v1/chunks/{chunk_id}", { params: { path: { chunk_id: "x" } } }),
    );
    await expect(call).rejects.toBeInstanceOf(ApiError);
    await expect(call).rejects.toMatchObject({ status: 404, code: "not-found" });
  });
});
