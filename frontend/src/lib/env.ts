import "server-only";

import { z } from "zod";

const schema = z.object({
  /** Where the FastAPI backend runs, without a slash at the end. */
  KBBOT_API_URL: z
    .url({ protocol: /^https?$/ })
    .default("http://127.0.0.1:8000")
    .transform((url) => url.replace(/\/+$/, "")),
  /** The shop this site belongs to, until login arrives (step 13.3). */
  KBBOT_TENANT: z
    .string()
    .regex(/^[a-z0-9][a-z0-9_-]{0,35}$/, "must be 1-36 lowercase letters, digits, - or _")
    .default("demo"),
});

export type Env = z.infer<typeof schema>;

/** Throws one readable error that names every wrong setting. An empty value counts as unset. */
export function readEnv(source: Record<string, string | undefined>): Env {
  const values = Object.fromEntries(Object.entries(source).filter(([, value]) => value?.trim()));
  const result = schema.safeParse(values);
  if (!result.success) {
    throw new Error(`Check frontend/.env.local:\n${z.prettifyError(result.error)}`);
  }
  return result.data;
}

let cached: Env | undefined;

/** The settings of this server. Checked when it starts (see startup.ts). */
export function env(): Env {
  return (cached ??= readEnv(process.env));
}
