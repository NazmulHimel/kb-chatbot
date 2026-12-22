import { authRouteDeps } from "@/lib/auth/server";
import { env } from "@/lib/env";
import { forward } from "@/lib/proxy";

/** Every call of the browser to the API goes through here; see `lib/proxy.ts`. */
async function handle(request: Request, { params }: RouteContext<"/api/v1/[...path]">) {
  const { path } = await params;
  return forward(request, path, {
    apiUrl: env().KBBOT_API_URL,
    refresh: authRouteDeps().refresh,
  });
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
export const PATCH = handle;
export const DELETE = handle;
