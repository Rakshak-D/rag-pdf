import { randomBytes } from "node:crypto";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Development only: the RAG-PDF server that `npm run dev` proxies API calls to.
const apiValue = process.env.RAG_PDF_DEV_API ?? "http://127.0.0.1:5173";

// A production hosted build must be tied to an owner-reviewed source asset.
function sourceOffer(): string {
  const tag = process.env.RAG_PDF_SOURCE_TAG;
  const base = "https://github.com/Rakshak-D/rag-pdf";
  if (!tag && process.env.VERCEL_ENV !== "production") return base + "#license";
  if (!tag || !/^v1\.\d+\.\d+$/.test(tag) ||
      !/^[a-f0-9]{40}$/.test(process.env.RAG_PDF_SOURCE_SHA ?? "") ||
      process.env.RAG_PDF_SOURCE_SHA !== process.env.VERCEL_GIT_COMMIT_SHA) {
    throw new Error("Review BUILD.json and configure the matching RAG-PDF source tag and commit before hosting.");
  }
  return base + "/releases/download/" + tag + "/RAG-PDF-Source.zip";
}

function loopbackOrigin(value: string): string {
  const target = new URL(value);
  const host = target.hostname.replace(/^\[|\]$/g, "").toLowerCase();
  const loopback = host === "localhost" || host === "::1" || /^127(?:\.\d{1,3}){3}$/.test(host);
  if (!loopback || target.protocol !== "http:" || target.username || target.password || target.pathname !== "/" || target.search) {
    throw new Error("RAG_PDF_DEV_API must be a loopback http:// origin");
  }
  return target.origin;
}

function contentSecurityPolicy(nonce?: string): string {
  return [
    "default-src 'self'",
    `script-src 'self'${nonce ? ` 'nonce-${nonce}'` : ""}`,
    "worker-src 'self' blob:",
    "connect-src 'self' ws://127.0.0.1:* ws://localhost:*",
    "img-src 'self' blob: data:",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
  ].join("; ");
}

export default defineConfig(({ command, mode }) => {
  const apiTarget = loopbackOrigin(apiValue);
  // React Fast Refresh injects an inline preamble in development; allow only it.
  const nonce = command === "serve" && mode === "development" ? randomBytes(18).toString("base64") : undefined;
  return {
    ...(nonce ? { html: { cspNonce: nonce } } : {}),
    cacheDir: ".vite-cache",
    plugins: [react()],
    define: { __SOURCE_URL__: JSON.stringify(sourceOffer()) },
    build: { chunkSizeWarningLimit: 1600, license: { fileName: "THIRD-PARTY.txt" } },
    server: {
      host: "127.0.0.1",
      port: 5174,
      strictPort: true,
      headers: { "Content-Security-Policy": contentSecurityPolicy(nonce), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer" },
      proxy: { "/api": { target: apiTarget, changeOrigin: true } },
    },
    preview: { headers: { "Content-Security-Policy": contentSecurityPolicy(), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer" } },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.{test,spec}.{ts,tsx}"],
      clearMocks: true,
      restoreMocks: true,
    },
  };
});
