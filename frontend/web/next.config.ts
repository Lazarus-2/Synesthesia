import type { NextConfig } from "next";

function buildApiOrigin(): string {
  const raw = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8001";
  try {
    return new URL(raw).origin;
  } catch {
    return "http://localhost:8001";
  }
}

function buildWsOrigin(httpOrigin: string): string {
  if (httpOrigin.startsWith("https://")) {
    return httpOrigin.replace(/^https:\/\//, "wss://");
  }
  if (httpOrigin.startsWith("http://")) {
    return httpOrigin.replace(/^http:\/\//, "ws://");
  }
  return "ws://localhost:8001";
}

const apiOrigin = buildApiOrigin();
const wsOrigin = buildWsOrigin(apiOrigin);

const contentSecurityPolicy = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:",
  "worker-src 'self' blob: data:",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self' data:",
  "img-src 'self' data: blob: https:",
  `media-src 'self' blob: data: ${apiOrigin} http://localhost:* http://127.0.0.1:* https:`,
  `connect-src 'self' data: blob: ${apiOrigin} ${wsOrigin} http://localhost:* http://127.0.0.1:* ws://localhost:* ws://127.0.0.1:* https: wss:`,
  "frame-src 'self' https://open.spotify.com",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

const nextConfig: NextConfig = {
  async headers() {
    return [
      {
        // Catch-all: apply baseline security + Cross-Origin Isolation headers
        // so window.crossOriginIsolated === true for SharedArrayBuffer while
        // preserving anonymous external artwork via COEP: credentialless.
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "SAMEORIGIN" },
          {
            key: "Referrer-Policy",
            value: "strict-origin-when-cross-origin",
          },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=()",
          },
          {
            key: "Cross-Origin-Opener-Policy",
            value: "same-origin",
          },
          {
            key: "Cross-Origin-Embedder-Policy",
            value: "credentialless",
          },
          {
            key: "Content-Security-Policy",
            value: contentSecurityPolicy,
          },
        ],
      },
    ];
  },
};

export default nextConfig;
