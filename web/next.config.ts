import type { NextConfig } from "next";

// The browser only ever talks to this origin: /api/* is proxied to the FastAPI backend, so the backend's
// httpOnly session cookie and CSRF cookie work without cross-origin requests.
const API_URL = process.env.API_URL || "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  // The signed-in area renders on the client (session + data fetched in the browser behind (app)/loading.tsx),
  // so automatic server-side instant-navigation validation has nothing to check there. Validate only routes that
  // export `instant` explicitly.
  experimental: { instantInsights: { validationLevel: "manual-warning" } },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
