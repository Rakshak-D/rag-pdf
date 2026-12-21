"""Optional single-browser boundary. Never installed by the local server."""
from __future__ import annotations

import secrets
import time
from typing import Any

from starlette.responses import JSONResponse, Response

from .security import Receive, Scope, Send

ORIGIN = "https://rag-pdf-rakshak.vercel.app"
HOST = b"127.0.0.1:5173"
METHODS = "GET, POST, PUT, PATCH, DELETE"
HEADERS = "authorization, content-type, x-filename, x-rag-pdf"
CORS = {
    "Access-Control-Allow-Origin": ORIGIN,
    "Access-Control-Expose-Headers": "Content-Disposition",
    "Vary": "Origin",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


class PairedEngine:
    """One Uvicorn event loop. Authorization changes never yield mid-transition."""

    def __init__(self, boundary: Any) -> None:
        self.boundary = boundary
        self.app_state = boundary.app_state
        self.code = self.token = b""
        self.deadline = self.code_deadline = self.last_print = 0.0

    def issue(self) -> None:
        self.token = b""
        self.show_code()
        self.deadline = self.code_deadline

    def show_code(self) -> None:
        # A navigation can cancel pagehide's DELETE. Only local terminal access
        # proves possession. A request alone must never evict a paired browser.
        now = time.monotonic()
        if not self.code or now >= self.code_deadline:
            self.code = secrets.token_urlsafe(18).encode()
            self.code_deadline = now + 300
        elif now - self.last_print < 3:
            return
        self.last_print = now
        print(f"Pair only at {ORIGIN}. Code: {self.code.decode()}", flush=True)

    def authorize(self, method: str, path: str, headers: dict[bytes, bytes]) -> Response | None:
        if method == "OPTIONS":
            requested = headers.get(b"access-control-request-headers", b"").decode("latin1")
            names = {item.strip().lower() for item in requested.split(",")}
            verb = headers.get(b"access-control-request-method", b"").decode("latin1")
            if (verb not in METHODS.split(", ") or not names <= set(HEADERS.split(", "))
                    or not {"authorization", "x-rag-pdf"} <= names):
                return Response(status_code=403)
            return Response(status_code=204, headers={
                **CORS, "Access-Control-Allow-Headers": HEADERS, "Access-Control-Allow-Methods": METHODS,
            })
        if method not in METHODS.split(", ") or headers.get(b"x-rag-pdf") != b"1":
            return Response(status_code=403)
        if time.monotonic() >= self.deadline:
            if not self.token:
                self.code = b""
            self.issue()
        auth = headers.get(b"authorization", b"")
        if path == "/api/pair/code":
            if method != "POST" or auth != b"Pair request":
                return Response(status_code=403, headers=CORS)
            self.show_code()
            return Response(status_code=204, headers=CORS)
        if path == "/api/pair" and method == "POST":
            if self.code and time.monotonic() < self.code_deadline and secrets.compare_digest(auth, b"Pair " + self.code):
                self.code = b""
                self.token = secrets.token_urlsafe(32).encode()
                self.deadline = time.monotonic() + 7200
                return JSONResponse({"token": self.token.decode()}, headers=CORS)
            return Response(status_code=401, headers=CORS)
        if not self.token or not secrets.compare_digest(auth, b"Bearer " + self.token):
            return Response(status_code=401, headers=CORS)
        if path == "/api/pair" and method == "DELETE":
            self.issue()
            return Response(status_code=204, headers=CORS)
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.boundary(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = {name.lower(): value for name, value in scope["headers"]}
        path = scope["path"]
        if (len(headers) != len(scope["headers"]) or headers.get(b"host") != HOST
                or headers.get(b"origin") != ORIGIN.encode()
                or not path.startswith("/api/") or path.startswith(("/api/v1", "/api/generation", "/api/developer", "/api/runtime", "/api/backup"))
                or scope.get("raw_path") != path.encode()
                or any(part in {".", ".."} for part in path.split("/"))):
            await Response(status_code=403)(scope, receive, send)
            return
        result = self.authorize(scope["method"], path, headers)
        if result is not None:
            await result(scope, receive, send)
            return

        async def cors_send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                existing = [(k, v) for k, v in message.get("headers", [])
                            if k.lower() not in {b"cache-control", b"vary", b"cross-origin-resource-policy"}]
                message = {**message, "headers": existing + [(k.lower().encode(), v.encode()) for k, v in CORS.items()]}
            await send(message)

        # Apply the ordinary product checks after validating the remote envelope.
        local_headers = [(k, v) for k, v in scope["headers"]
                         if k.lower() not in {b"origin", b"sec-fetch-site", b"authorization"}]
        await self.boundary({**scope, "headers": local_headers}, receive, cors_send)
