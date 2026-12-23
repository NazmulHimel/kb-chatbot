import { z } from "zod";

// Runs in the browser before the app. Zod tries `new Function("")` to see whether it may
// compile its parsers; the pages' policy forbids eval (`lib/security-headers.ts`), and the
// browser reports the refused try as a violation even though Zod catches it. Without the
// try, Zod parses the same way, only without compiling.
z.config({ jitless: true });
