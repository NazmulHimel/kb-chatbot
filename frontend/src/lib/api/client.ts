import createClient from "openapi-fetch";

import { identityHeaders, noticeResponse } from "./identity";
import { ApiError } from "./problem";
import type { paths } from "./schema";

/**
 * Typed calls to the backend, for the browser. They go to this site's forwarding route
 * (`/api/v1/...`), which adds who is asking; paths and bodies are checked against the
 * backend's OpenAPI schema at compile time.
 */
export const api = createClient<paths>({
  // `Request` needs a full address outside of browsers (tests); in the browser this is the site.
  baseUrl: globalThis.location?.origin ?? "",
  // Looked up at each call rather than once, so tests can replace it.
  fetch: async (request) => {
    const identity = await identityHeaders();
    for (const [name, value] of Object.entries(identity)) request.headers.set(name, value);
    const response = await globalThis.fetch(request);
    noticeResponse(response);
    return response;
  },
});

/** The data of a successful call. Throws {@link ApiError} otherwise, so TanStack Query sees a failure. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;
  if (!response.ok) throw new ApiError(response.status, error);
  return data as T;
}
