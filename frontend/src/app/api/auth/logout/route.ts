import { logOut } from "@/lib/auth/routes";
import { authRouteDeps } from "@/lib/auth/server";

/** Ends the login; see `lib/auth/routes.ts`. */
export function POST(request: Request) {
  return logOut(request, authRouteDeps());
}
