import "server-only";

import { env } from "./env";

/** Next.js would keep running and answer every visitor with an error 500. */
export function stopOnWrongSettings(): void {
  try {
    env();
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exit(1);
  }
}
