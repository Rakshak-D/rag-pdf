"""Compose and run the product server: API, background indexer, and the built UI."""

from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import logging
import mimetypes
from pathlib import Path
import sys
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .api import Services, build_routes
from .chat import ChatService
from .config import AppConfig, ConfigurationError
from .db import Database
from .indexer import Indexer
from .library import Library
from .ollama import OllamaClient
from .retrieval import Retriever
from .security import CSP, BoundaryMiddleware
from .settings import SettingsStore


LOGGER = logging.getLogger("rag_pdf")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("application/wasm", ".wasm")

_MISSING_UI = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>RAG-PDF</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:4rem auto;padding:0 1rem;color:#1c1b19}
code{background:#f1efe9;padding:.1em .35em;border-radius:4px}</style></head><body>
<h1>The interface has not been built yet</h1>
<p>Start RAG-PDF with <code>python scripts/start_local_app.py</code>, which builds the interface automatically,
or run <code>npm ci</code> and <code>npm run build</code> in the <code>frontend</code> folder.</p></body></html>"""


def build_services(config: AppConfig, *, ollama: OllamaClient | None = None) -> Services:
    config.prepare()
    db = Database(config.database_path)
    client = ollama or OllamaClient(config.ollama_url)
    settings = SettingsStore(db)
    retriever = Retriever(db, client)
    library = Library(db, config)
    indexer = Indexer(db, config, client, settings)
    chat = ChatService(db, client, retriever, settings, answer_timeout=config.answer_timeout_seconds)
    return Services(config, db, client, settings, library, indexer, retriever, chat)


def _static_handler(dist: Path, research_enabled: bool = False) -> Any:
    root = dist.resolve()

    async def serve(request: Request) -> Response:
        relative = request.path_params.get("path", "")
        if relative.startswith("api/") or relative == "api":
            return JSONResponse({"error": {"code": "not_found", "message": ""}}, status_code=404)
        index = root / "index.html"
        if not index.is_file():
            return HTMLResponse(_MISSING_UI, status_code=503)
        candidate = (root / relative).resolve() if relative else index
        try:
            candidate.relative_to(root)
        except ValueError:
            return JSONResponse({"error": {"code": "not_found", "message": ""}}, status_code=404)
        if relative and candidate.is_file():
            cache = "public, max-age=31536000, immutable" if relative.startswith("assets/") else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        if "." in relative.rsplit("/", 1)[-1]:
            return JSONResponse({"error": {"code": "not_found", "message": ""}}, status_code=404)
        entry = index
        if relative == "research" or relative.startswith("research/"):
            # The research workbench is a separate single-page app under /research/.
            research = root / "research.html"
            if not research_enabled or not research.is_file():
                return JSONResponse({"error": {"code": "research_disabled", "message": "Start RAG-PDF with --research to use the research workbench."}}, status_code=404)
            entry = research
        return FileResponse(entry, media_type="text/html", headers={"Cache-Control": "no-cache", "Content-Security-Policy": CSP})

    return serve


def create_app(config: AppConfig, *, services: Services | None = None, start_indexer: bool = True) -> Starlette:
    services = services or build_services(config)

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> Any:
        if start_indexer:
            await run_in_threadpool(services.library.sweep_orphans)
            services.indexer.start()
        try:
            yield
        finally:
            services.indexer.stop()

    routes: list[Any] = build_routes(services)
    routes.append(Route("/{path:path}", _static_handler(config.frontend_dist, config.research_enabled), methods=["GET", "HEAD"]))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.services = services
    inner: Any = app
    if config.research_enabled:
        from .research import ResearchDispatcher, build_research_apps

        research = build_research_apps(config)
        services.research_error = research.error
        inner = ResearchDispatcher(app, research)
    boundary = BoundaryMiddleware(inner, allowed_hosts=config.allowed_hosts, allowed_origins=config.allowed_origins)
    boundary.app_state = app.state  # type: ignore[attr-defined]
    return boundary  # type: ignore[return-value]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the RAG-PDF server")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--research", action="store_true", help="Also serve the research workbench")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore"):  # one line per Ollama status poll otherwise
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        config = AppConfig.from_environment(port=args.port, research_enabled=True if args.research else None)
        app = create_app(config)
    except ConfigurationError as exc:
        print(f"RAG-PDF configuration error: {exc.code}", file=sys.stderr)
        return 2
    import uvicorn

    chat = app.app_state.services.chat  # type: ignore[attr-defined]

    class Server(uvicorn.Server):
        def handle_exit(self, sig: int, frame: Any) -> None:
            chat.request_shutdown()  # answers being written end now and keep their text
            super().handle_exit(sig, frame)
            # uvicorn re-raises the signal after a clean shutdown, which Windows
            # reports as a crash (exit code 3 for Ctrl+Break); exit normally instead.
            self._captured_signals.clear()

    server = Server(uvicorn.Config(app, host=config.host, port=config.port, log_level="warning", access_log=False,
                                   timeout_graceful_shutdown=10))
    server.run()
    return 0 if server.started else 1
