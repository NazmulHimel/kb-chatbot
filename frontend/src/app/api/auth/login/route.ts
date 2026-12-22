import { logIn } from "@/lib/auth/routes";
import { authRouteDeps } from "@/lib/auth/server";

/** The login form sends e-mail and password here; see `lib/auth/routes.ts`. */
export function POST(request: Request) {
  return logIn(request, authRouteDeps());
}
