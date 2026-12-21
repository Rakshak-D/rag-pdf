"""Request boundary for the loopback server.

Threat model: the server listens on 127.0.0.1 only. Other programs running as
the same user are trusted to the same degree as the user's files (they could
read the database directly). The boundary protects against *web pages* in the
user's browser reaching the local API:

* the Host header must name this server (defeats DNS rebinding);
* cross-site requests are rejected using ``Sec-Fetch-Site`` and ``Origin``;
* state-changing requests must carry ``X-RAG-PDF: 1``. Browsers only send a
  custom header cross-origin after a CORS preflight, which this server never
  grants in local mode. The optional paired launcher authenticates a single
  production origin in an outer boundary before invoking this one. The optional research
  workbench's historical paths accept an exact same-origin ``Origin`` instead;
* responses forbid framing and MIME sniffing.

Decisions use the raw ASGI path and headers only, never a reconstructed URL.
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable


Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
    "font-src 'self'; connect-src 'self'; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)


class BoundaryMiddleware:
    def __init__(self, app: Callable[..., Awaitable[None]], *, allowed_hosts: frozenset[str],
                 allowed_origins: frozenset[str]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.allowed_origins = allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await _reject(send, 403, "protocol_rejected")
            return
        headers: dict[str, str] = {}
        for raw_name, raw_value in scope.get("headers", []):
            name = raw_name.decode("latin-1").lower()
            if name in headers:
                if name in {"host", "origin", "sec-fetch-site", "x-rag-pdf"}:
                    await _reject(send, 400, "duplicate_header")
                    return
                continue
            headers[name] = raw_value.decode("latin-1")
        if headers.get("host", "").lower() not in self.allowed_hosts:
            await _reject(send, 421, "host_rejected")
            return
        method = scope.get("method", "GET").upper()
        origin = headers.get("origin")
        if origin is not None and origin not in self.allowed_origins:
            await _reject(send, 403, "origin_rejected")
            return
        site = headers.get("sec-fetch-site")
        if site is not None and site not in {"same-origin", "none"}:
            await _reject(send, 403, "cross_site_rejected")
            return
        raw_path = scope.get("raw_path") or scope.get("path", "").encode("latin-1")
        path = raw_path.split(b"?", 1)[0]
        if method not in _SAFE_METHODS and headers.get("x-rag-pdf") != "1" and (
                scope.get("path", "").startswith(("/api/", "/bootstrap-api/")) or
                path.startswith(b"/api/") or path.startswith(b"/bootstrap-api/")):
            # The research workbench UI predates the client header; it is accepted
            # only from this application's own verified origin.
            legacy = path.startswith(b"/api/v1/") or path.startswith(b"/bootstrap-api/")
            if not (legacy and origin in self.allowed_origins and site in {None, "same-origin"}):
                await _reject(send, 403, "client_header_required")
                return
        if method == "OPTIONS":
            await _reject(send, 405, "method_not_allowed")
            return

        async def secured_send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                existing = [(k, v) for k, v in message.get("headers", []) if k.lower() not in {
                    b"x-frame-options", b"x-content-type-options", b"referrer-policy", b"cross-origin-resource-policy"}]
                existing += [
                    (b"x-frame-options", b"DENY"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cross-origin-resource-policy", b"same-origin"),
                ]
                if not any(k.lower() == b"cache-control" for k, _ in existing) and path.startswith(b"/api/"):
                    existing.append((b"cache-control", b"no-store"))
                message = {**message, "headers": existing}
            await send(message)

        await self.app(scope, receive, secured_send)


async def _reject(send: Send, status: int, code: str) -> None:
    body = json.dumps({"error": {"code": code, "message": "This request was blocked by the local security policy."}}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
    ]})
    await send({"type": "http.response.body", "body": body})
