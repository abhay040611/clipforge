import type { NextConfig } from "next";

// The browser only ever talks to this origin: /api/* is proxied to the FastAPI backend, so the backend's
// httpOnly session cookie and CSRF cookie work without cross-origin requests.
const API_URL = process.env.API_URL || "http://127.0.0.1:8000";
// Uploads go straight to object storage and clips play from it (presigned URLs), so its origin is allowed for
// fetch and media. Set S3_PUBLIC_ORIGIN to the public storage origin in production.
const S3_ORIGIN = process.env.S3_PUBLIC_ORIGIN || "http://127.0.0.1:58333";
const DEV = process.env.NODE_ENV !== "production";
const CSP = [
  "default-src 'self'",
  // Next.js inline bootstrap scripts need 'unsafe-inline'; dev mode (React refresh) also needs eval
  `script-src 'self' 'unsafe-inline'${DEV ? " 'unsafe-eval'" : ""} https://checkout.razorpay.com`,
  "style-src 'self' 'unsafe-inline'",
  `img-src 'self' data: blob: ${S3_ORIGIN}`,
  `media-src 'self' blob: ${S3_ORIGIN}`,
  "font-src 'self' data:",
  `connect-src 'self' ${S3_ORIGIN} https://lumberjack.razorpay.com${DEV ? " ws: wss:" : ""}`,
  "frame-src https://api.razorpay.com https://checkout.razorpay.com",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self' https://checkout.stripe.com",
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  // Container builds (infra/docker/web.Dockerfile) set NEXT_OUTPUT=standalone: a self-contained server.js
  ...(process.env.NEXT_OUTPUT === "standalone" ? { output: "standalone" as const } : {}),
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
          { key: "Content-Security-Policy", value: CSP },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(self \"https://checkout.razorpay.com\")" },
        ],
      },
    ];
  },
};

export default nextConfig;
