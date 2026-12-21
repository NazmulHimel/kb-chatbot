import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Every page depends on its visitor (language, login), so there is nothing to prerender.
  cacheComponents: false,
  typedRoutes: true,
  poweredByHeader: false,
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
