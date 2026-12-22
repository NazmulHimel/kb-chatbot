import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
    plugins: [react()],
    resolve: {
        tsconfigPaths: true,
        // The real module only allows imports from server components; tests run outside of Next.js.
        alias: { "server-only": fileURLToPath(new URL("./tests/empty.ts", import.meta.url)) },
    },
    test: {
        restoreMocks: true,
        unstubGlobals: true,
        projects: [
            // Starting a simulated browser is slow, so only component tests get one.
            {
                extends: true,
                test: { name: "logic", environment: "node", include: ["src/**/*.test.ts"] },
            },
            {
                extends: true,
                test: {
                    name: "components",
                    environment: "jsdom",
                    include: ["src/**/*.test.tsx"],
                    setupFiles: ["./tests/setup.ts"],
                },
            },
        ],
    },
});
