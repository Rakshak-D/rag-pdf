import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

// Development only: the RAG-PDF server that `npm run dev` proxies API calls to.
const apiValue = process.env.RAG_PDF_DEV_API ?? "http://127.0.0.1:5173";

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

const root = fileURLToPath(new URL(".", import.meta.url));

export default defineConfig(({ command, mode }) => {
  const legacyGateway = command === "serve" && process.env.VITE_RAG_LOCAL_GATEWAY === "true";
  const gatewayTarget = process.env.RAG_WORKBENCH_LOCAL_GATEWAY_TARGET;
  if (legacyGateway && !gatewayTarget) {
    throw new Error("Legacy gateway mode requires a loopback gateway target");
  }
  const apiTarget = loopbackOrigin(legacyGateway ? gatewayTarget! : apiValue);
  // React Fast Refresh injects an inline preamble in development; allow only it.
  const nonce = command === "serve" && mode === "development" ? randomBytes(18).toString("base64") : undefined;
  return {
    ...(nonce ? { html: { cspNonce: nonce } } : {}),
    cacheDir: ".vite-cache",
    plugins: [react(), ...(legacyGateway ? [{
      name: "legacy-research-entry",
      configureServer(server) {
        server.middlewares.use((request, _response, next) => {
          const path = request.url?.split("?", 1)[0] ?? "";
          if (request.method === "GET" && request.headers.accept?.includes("text/html")
              && /^(?:\/$|\/index\.html$|\/(?:chat|documents|artifacts|experiments|settings|research|jobs|index-builds|ask|overview)(?:\/|$))/.test(path)) {
            request.url = "/research.html";
          }
          next();
        });
      },
    } satisfies Plugin] : [])],
    // The research workbench UI (src/main.tsx) reaches its APIs through same-origin
    // paths served by the RAG-PDF server; it never holds credentials. Tests keep
    // the variable unset so the legacy component tests exercise their own modes.
    ...(process.env.VITEST ? {} : { define: { "import.meta.env.VITE_RAG_LOCAL_GATEWAY": JSON.stringify("true"), "import.meta.env.VITE_RAG_WORKBENCH_DEV_ROOT": JSON.stringify(legacyGateway) } }),
    build: {
      rollupOptions: { input: { main: `${root}index.html`, research: `${root}research.html` } },
      chunkSizeWarningLimit: 1600,
    },
    server: {
      host: "127.0.0.1",
      port: 5174,
      strictPort: true,
      headers: { "Content-Security-Policy": contentSecurityPolicy(nonce), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer" },
      proxy: {
        "/api": { target: apiTarget, changeOrigin: !legacyGateway },
        "/bootstrap-api": { target: apiTarget, changeOrigin: !legacyGateway },
        "/health": { target: apiTarget, changeOrigin: !legacyGateway },
      },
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
