const origin = "https://rag-pdf-rakshak.vercel.app";
const engine = "http://127.0.0.1:5173";
export const hosted = location.origin === origin;
let token = "";

function headers(value: string) {
  return { Authorization: value, "X-RAG-PDF": "1" };
}

export async function requestPairingCode() {
  if (!hosted) return false;
  const response = await fetch(engine + "/api/pair/code", {
    method: "POST", credentials: "omit", redirect: "error",
    headers: headers("Pair request"), signal: AbortSignal.timeout(8000),
  });
  return response.status === 204;
}

export async function pair(code: string) {
  if (!hosted) throw new Error("Open the production site to pair.");
  const response = await fetch(engine + "/api/pair", {
    method: "POST", credentials: "omit", redirect: "error",
    headers: headers("Pair " + code.trim()), signal: AbortSignal.timeout(30000),
  });
  if (!response.ok) return false;
  token = (await response.json()).token;
  return Boolean(token);
}

export async function disconnect(reload = true) {
  const current = token;
  token = "";
  if (current) {
    try {
      await fetch(engine + "/api/pair", {
        method: "DELETE", credentials: "omit", redirect: "error", keepalive: true,
        headers: headers("Bearer " + current), signal: AbortSignal.timeout(3000),
      });
    } catch {
      // Stopping the engine always invalidates an unreachable session.
    } finally {
      if (reload) location.replace("/");
    }
  }
}

export async function engineFetch(path: string, init: RequestInit = {}) {
  if (!hosted) return fetch(path, init);
  if (!token || !path.startsWith("/api/")) throw new Error("Disconnected");
  const response = await fetch(engine + path, {
    ...init, headers: { ...init.headers, ...headers("Bearer " + token) },
    cache: "no-store", credentials: "omit", redirect: "error",
  });
  if (response.status === 401) location.replace("/");
  return response;
}
