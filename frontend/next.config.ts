import type { NextConfig } from "next";

import { STATIC_HEADERS } from "./src/lib/security-headers";

const nextConfig: NextConfig = {
  // Every page depends on its visitor (language, login), so there is nothing to prerender.
  cacheComponents: false,
  typedRoutes: true,
  poweredByHeader: false,
  // For the Docker image only: `next start` does not work with such a build.
  output: process.env.BUILD_STANDALONE === "1" ? "standalone" : undefined,
  // The page policy and frame rules are set per request by src/proxy.ts.
  async headers() {
    return [{ source: "/:path*", headers: STATIC_HEADERS }];
  },
  // Do not write instructions for coding tools into this repository or interrupt builds.
  agentRules: false,
  experimental: { agentUpgrade: false },
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" },
    },
  },
};

export default nextConfig;
