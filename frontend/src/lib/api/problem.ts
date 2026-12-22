import { z } from "zod";

/** RFC 7807 problem details, as the backend and the forwarding route send them. */
const problemSchema = z.looseObject({
  type: z.string().optional(),
  status: z.number().int().optional(),
  detail: z.string().optional(),
  request_id: z.string().optional(),
});

const PROBLEM_TYPE_BASE = "urn:kbbot:problem:";

/** A request the API refused or could not answer. */
export class ApiError extends Error {
  /** HTTP status of the response. */
  readonly status: number;
  /** The backend's error code, such as `not-found`; `http-<status>` if there is none. */
  readonly code: string;
  /** Text from the backend; meant for logs and debugging, the page shows its own words. */
  readonly detail: string | undefined;
  /** Ties the error to the backend's log lines. */
  readonly requestId: string | undefined;

  constructor(status: number, body: unknown) {
    const problem = problemSchema.safeParse(body);
    const { type, detail, request_id: requestId } = problem.success ? problem.data : {};
    const code = type?.startsWith(PROBLEM_TYPE_BASE)
      ? type.slice(PROBLEM_TYPE_BASE.length)
      : `http-${status}`;
    super(detail ? `${code}: ${detail}` : code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.requestId = requestId;
  }
}

/** The error of a response that is not ok. Its body may be anything, or nothing. */
export async function apiError(response: Response): Promise<ApiError> {
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = undefined;
  }
  return new ApiError(response.status, body);
}
