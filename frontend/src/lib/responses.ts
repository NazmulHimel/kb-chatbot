/** RFC 7807 problem details, in the backend's format, for errors this server answers itself. */
export function problem(
  status: number,
  code: string,
  detail: string,
  headers: HeadersInit = {},
): Response {
  const response = Response.json(
    { type: `urn:kbbot:problem:${code}`, status, detail },
    { status, headers },
  );
  response.headers.set("content-type", "application/problem+json");
  return response;
}

export const crossSiteRefused = () =>
  problem(403, "cross-site-request", "Changing requests must come from this site");

export const backendUnavailable = () =>
  problem(502, "backend-unavailable", "The API server cannot be reached");
