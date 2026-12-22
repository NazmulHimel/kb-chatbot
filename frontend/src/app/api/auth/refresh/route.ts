import { refreshThenGo } from "@/lib/auth/routes";
import { authRouteDeps } from "@/lib/auth/server";

/** Pages send the visitor here to renew the login; see `lib/auth/routes.ts`. */
export function GET(request: Request) {
  return refreshThenGo(request, authRouteDeps());
}
