"""Compose and run the product server: API, background indexer, and the built UI."""

from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import logging
import mimetypes
import os
from pathlib import Path
import socket
import sys
from typing import Any, Callable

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
from .figures import FigureIndex
from .picture_search import PictureSearch
from .providers import EmbeddingBackend
from .research_embeddings import ResearchEmbeddings
from .memory import Memory
from .library import Library
from .notes import NotesStore
from .ollama import OllamaClient
from .retrieval import Retriever
from .search import Search
from .security import CSP, BoundaryMiddleware
from .semantic import Semantic
from .settings import SettingsStore
from .studio import Studio
from .visuals import Visuals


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
    research = (ResearchEmbeddings(config.research_python, config.model_cache_dir, config.temp_dir)
                if config.research_python and config.model_cache_dir else None)
    embeddings = EmbeddingBackend(client, research)
    embeddings.semantic = Semantic(db, settings, getattr(client, "local_only", False))
    retriever = Retriever(db, embeddings)
    library = Library(db, config)
    visuals = Visuals(library, config)
    memory = Memory(db)
    figure_index = FigureIndex(db, embeddings, visuals)
    pictures = PictureSearch(db, embeddings, settings, figure_index)
    chat = ChatService(db, client, retriever, settings, answer_timeout=config.answer_timeout_seconds, visuals=visuals,
                       memory=memory, figure_index=figure_index, pictures=pictures)
    indexer = Indexer(db, config, embeddings, settings, pictures=pictures, foreground=lambda: chat.answering)
    return Services(config, db, client, settings, library, indexer, retriever, chat, NotesStore(db),
                    Search(db, embeddings, retriever, settings), Studio(db, client, retriever, settings, chat, visuals),
                    visuals=visuals, memory=memory, embeddings=embeddings, pictures=pictures)


def _static_handler(dist: Path) -> Any:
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
        return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache", "Content-Security-Policy": CSP})

    return serve


def create_app(config: AppConfig, *, services: Services | None = None, start_indexer: bool = True, desktop_root=None) -> Starlette:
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
            if services.embeddings is not None and services.embeddings.research is not None:
                services.embeddings.research.close()
            services.ollama.close()

    routes: list[Any] = build_routes(services)
    if not services.chat.generation.local_only:
        from .transfer import transfer_routes
        routes.extend(transfer_routes(config, desktop_root))
    if (os.environ.get("RAG_PDF_DEVELOPER_API") == "1" and not config.research_enabled
            and not services.chat.generation.local_only):
        from .developer import developer_routes
        routes.extend(developer_routes(config, services.db, services, routes))
    routes.append(Route("/{path:path}", _static_handler(config.frontend_dist), methods=["GET", "HEAD"]))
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


def run_server(app: Starlette, config: AppConfig, *, on_ready: Callable[[], None] | None = None) -> int:
    import uvicorn

    services = app.app_state.services  # type: ignore[attr-defined]

    class Server(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started and not self.should_exit and on_ready is not None:
                on_ready()

        def handle_exit(self, sig: int, frame: Any) -> None:
            services.chat.request_shutdown()
            services.studio.jobs.request_shutdown()
            super().handle_exit(sig, frame)
            # Uvicorn replays handled signals after graceful shutdown. The CLI
            # owns the exit status, while actual startup exceptions still propagate.
            self._captured_signals.clear()

    server = Server(uvicorn.Config(app, host=config.host, port=config.port, log_level="warning", access_log=False,
                                   lifespan="on", timeout_graceful_shutdown=10))
    server.run()
    return 0 if server.started else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the RAG-PDF server")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--research", action="store_true", help="Also serve the research APIs (/api/v1, /bootstrap-api)")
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
    return run_server(app, config)
