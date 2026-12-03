"""Optional in-process research APIs (``--research``).

The original evaluation pipeline — RunPlans, fingerprinted Chroma indexes,
evaluation and ablation jobs, artifacts — is preserved unchanged for research
reproducibility, and is used from the notebooks and these HTTP APIs. (Its old
browser workbench was retired with the 2026-11-30 redesign: the application
has one interface.) The two APIs run inside this server behind the same
loopback boundary. Each receives a per-run bearer token injected server-side,
so a client never holds a credential and the research code's own
authentication remains in force.

Research state keeps its historical locations (``.local-state/`` root and
``data/indexes``); its PDF source folder is ``data/research-library`` so
research corpora stay separate from the user's product library.
"""

from __future__ import annotations

from contextlib import AsyncExitStack
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import secrets
from typing import Any, Awaitable, Callable

from .config import PROJECT_ROOT, AppConfig


LOGGER = logging.getLogger(__name__)
ASGI = Callable[..., Awaitable[None]]


@dataclass
class ResearchApps:
    ordinary: Any | None
    bootstrap: Any | None
    ordinary_token: str
    bootstrap_token: str
    error: str | None


def _paths(environ: dict[str, str]) -> dict[str, Path]:
    state = Path(environ.get("RAG_WORKBENCH_LOCAL_STATE_DIR") or PROJECT_ROOT / ".local-state")
    return {
        "source": Path(environ.get("RAG_WORKBENCH_DATA_DIR") or PROJECT_ROOT / "data" / "research-library"),
        "indexes": Path(environ.get("RAG_WORKBENCH_INDEX_STORAGE_ROOT") or PROJECT_ROOT / "data" / "indexes"),
        "state": state,
        "bootstrap_state": Path(environ.get("RAG_WORKBENCH_BOOTSTRAP_STATE_DIR") or state / "bootstrap"),
        "artifacts": Path(environ.get("RAG_WORKBENCH_ARTIFACT_STORE_DIR") or state / "artifacts"),
        "catalog": Path(environ.get("RAG_WORKBENCH_CATALOG_DB_PATH") or state / "catalog.sqlite3"),
        "jobs": Path(environ.get("RAG_WORKBENCH_JOBS_DB_PATH") or state / "jobs.sqlite3"),
    }


def build_research_apps(config: AppConfig, environ: dict[str, str] | None = None) -> ResearchApps:
    values = dict(os.environ if environ is None else environ)
    ordinary_token, bootstrap_token = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
    paths = _paths(values)
    try:
        for key in ("source", "indexes", "state", "bootstrap_state"):
            paths[key].mkdir(parents=True, exist_ok=True)
        from backend.app.runtime import LocalRuntimeSettings, build_runtime
        from backend.bootstrap_app.runtime import BootstrapSettings, build_bootstrap_runtime

        ordinary = build_runtime(LocalRuntimeSettings(
            api_token=ordinary_token, data_dir=paths["source"], artifact_store_dir=paths["artifacts"],
            catalog_db_path=paths["catalog"], jobs_db_path=paths["jobs"], index_storage_root=paths["indexes"],
        )).app
        bootstrap = build_bootstrap_runtime(BootstrapSettings(
            api_token=bootstrap_token, source_root=paths["source"], storage_root=paths["indexes"],
            state_dir=paths["bootstrap_state"],
        )).app
        return ResearchApps(ordinary, bootstrap, ordinary_token, bootstrap_token, None)
    except ImportError:
        LOGGER.warning("research workbench unavailable: research dependencies are not installed")
        return ResearchApps(None, None, ordinary_token, bootstrap_token, "research_dependencies_missing")
    except Exception as exc:  # configuration codes only; never paths
        code = getattr(exc, "error_code", None) or getattr(exc, "code", None) or "research_configuration_failed"
        LOGGER.warning("research workbench unavailable: %s", code)
        return ResearchApps(None, None, ordinary_token, bootstrap_token, str(code))


async def _unavailable(send: Any, code: str) -> None:
    body = json.dumps({"error": {"code": code, "message": "The research workbench is not available. See the research section of the README."}}).encode()
    await send({"type": "http.response.start", "status": 503, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


class ResearchDispatcher:
    """Route the research workbench's historical paths to its unmodified apps."""

    def __init__(self, product: ASGI, research: ResearchApps) -> None:
        self.product = product
        self.research = research

    @staticmethod
    def _with_token(scope: dict[str, Any], token: str, path: str | None = None) -> dict[str, Any]:
        headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in {b"authorization", b"host"}]
        headers += [(b"authorization", f"Bearer {token}".encode()), (b"host", b"127.0.0.1")]
        updated = {**scope, "headers": headers}
        if path is not None:
            updated["path"] = path
            updated["raw_path"] = path.encode("latin-1")
        return updated

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        path: str = scope.get("path", "")
        research = self.research
        if path == "/health" or path.startswith("/api/v1/"):
            if research.ordinary is None:
                await _unavailable(send, research.error or "research_unavailable")
                return
            await research.ordinary(self._with_token(scope, research.ordinary_token), receive, send)
            return
        if path.startswith("/bootstrap-api/"):
            if research.bootstrap is None:
                await _unavailable(send, research.error or "research_unavailable")
                return
            upstream = "/health" if path == "/bootstrap-api/health" else "/api" + path.removeprefix("/bootstrap-api")
            await research.bootstrap(self._with_token(scope, research.bootstrap_token, upstream), receive, send)
            return
        await self.product(scope, receive, send)

    async def _lifespan(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        # Run the research apps' own startup/shutdown (job managers) around the product lifespan.
        async with AsyncExitStack() as stack:
            for app in (self.research.ordinary, self.research.bootstrap):
                if app is not None:
                    await stack.enter_async_context(app.router.lifespan_context(app))
            await self.product(scope, receive, send)
