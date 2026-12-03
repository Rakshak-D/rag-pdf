"""Validated runtime configuration for the product server.

All defaults live inside the checkout. Environment variables exist for tests
and for users who deliberately keep their library elsewhere.
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_PORT = 5173
MAX_UPLOAD_BYTES_CEILING = 1024 * 1024 * 1024


class ConfigurationError(ValueError):
    """A configuration problem with a stable, path-free code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _loopback_host(value: str) -> str:
    if value == "localhost":
        return "127.0.0.1"
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ConfigurationError("host_must_be_loopback") from exc
    if not address.is_loopback:
        raise ConfigurationError("host_must_be_loopback")
    return address.compressed


def _ollama_url(value: str) -> str:
    raw = value.strip()
    if "://" not in raw:
        raw = f"http://{raw}"
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ConfigurationError("ollama_url_invalid")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ConfigurationError("ollama_url_invalid")
    host = parsed.hostname
    if host == "0.0.0.0":
        host = "127.0.0.1"
    port = parsed.port or 11434
    if ":" in host:
        host = f"[{host}]"
    return f"{parsed.scheme}://{host}:{port}"


def _dev_origin(value: str) -> str | None:
    """The Vite development server's origin (npm run dev); loopback only."""
    if not value:
        return None
    parsed = urlsplit(value)
    try:
        loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        loopback = parsed.hostname == "localhost"
    if parsed.scheme != "http" or not loopback or not parsed.port or parsed.path not in {"", "/"} or parsed.query:
        raise ConfigurationError("dev_origin_invalid")
    return f"http://{parsed.hostname}:{parsed.port}"


def _positive_int(raw: str, code: str, maximum: int) -> int:
    if not raw.isdecimal():
        raise ConfigurationError(code)
    value = int(raw)
    if not 0 < value <= maximum:
        raise ConfigurationError(code)
    return value


def _research_python(values: Mapping[str, str], *, real_start: bool) -> Path | None:
    """The research interpreter: ``RAG_PDF_RESEARCH_PYTHON`` (``off`` disables), or for a normal
    start the checkout's own ``rag-env`` when it exists. Tests pass an environment and get neither."""
    raw = values.get("RAG_PDF_RESEARCH_PYTHON", "").strip()
    if raw.casefold() == "off":
        return None
    if raw:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            raise ConfigurationError("research_python_must_be_absolute")
        return candidate
    if not real_start:
        return None
    default = PROJECT_ROOT / "rag-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return default if default.is_file() else None


@dataclass(frozen=True)
class AppConfig:
    """Paths and limits for one running product server."""

    library_dir: Path
    state_dir: Path
    temp_dir: Path
    frontend_dist: Path
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    ollama_url: str = "http://127.0.0.1:11434"
    max_upload_bytes: int = 256 * 1024 * 1024
    max_pages: int = 3000
    extraction_timeout_seconds: int = 600
    extraction_memory_bytes: int = 2 * 1024 * 1024 * 1024
    answer_timeout_seconds: int = 600
    research_enabled: bool = False
    dev_origin: str | None = None
    #: Interpreter for the optional research embedding providers; None leaves them unavailable.
    research_python: Path | None = None
    model_cache_dir: Path | None = None

    @property
    def database_path(self) -> Path:
        return self.state_dir / "rag-pdf.sqlite3"

    @property
    def allowed_hosts(self) -> frozenset[str]:
        return frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})

    @property
    def allowed_origins(self) -> frozenset[str]:
        origins = {f"http://{host}" for host in self.allowed_hosts}
        if self.dev_origin:
            origins.add(self.dev_origin)
        return frozenset(origins)

    def prepare(self) -> None:
        """Create owned directories. Never deletes or moves anything."""
        paths = [self.library_dir, self.state_dir, self.temp_dir]
        resolved = [path.resolve() for path in paths]
        for index, first in enumerate(resolved):
            for second in resolved[index + 1:]:
                if first == second or first in second.parents or second in first.parents:
                    raise ConfigurationError("storage_paths_overlap")
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None, **overrides: object) -> "AppConfig":
        values = os.environ if environ is None else environ

        def path(name: str, default: Path) -> Path:
            raw = values.get(name, "").strip()
            candidate = Path(raw).expanduser() if raw else default
            if not candidate.is_absolute():
                raise ConfigurationError("storage_path_must_be_absolute")
            return candidate

        ollama_raw = values.get("RAG_PDF_OLLAMA_URL", "").strip() or values.get("OLLAMA_HOST", "").strip() or "http://127.0.0.1:11434"
        settings: dict[str, object] = {
            "library_dir": path("RAG_PDF_LIBRARY_DIR", PROJECT_ROOT / "data" / "library"),
            "state_dir": path("RAG_PDF_STATE_DIR", PROJECT_ROOT / ".local-state" / "app"),
            "temp_dir": path("RAG_PDF_TEMP_DIR", PROJECT_ROOT / ".local-temp" / "app"),
            "frontend_dist": path("RAG_PDF_FRONTEND_DIST", PROJECT_ROOT / "frontend" / "dist"),
            "host": _loopback_host(values.get("RAG_PDF_HOST", "127.0.0.1").strip() or "127.0.0.1"),
            "port": _positive_int(values.get("RAG_PDF_PORT", str(DEFAULT_PORT)).strip(), "port_invalid", 65535),
            "ollama_url": _ollama_url(ollama_raw),
            "max_upload_bytes": _positive_int(
                values.get("RAG_PDF_MAX_UPLOAD_MB", "256").strip(), "upload_limit_invalid", MAX_UPLOAD_BYTES_CEILING // (1024 * 1024)
            ) * 1024 * 1024,
            "answer_timeout_seconds": _positive_int(
                values.get("RAG_PDF_ANSWER_TIMEOUT", "600").strip(), "answer_timeout_invalid", 24 * 3600),
            "research_enabled": values.get("RAG_PDF_ENABLE_RESEARCH", "").strip() in {"1", "true", "yes"},
            "dev_origin": _dev_origin(values.get("RAG_PDF_DEV_ORIGIN", "").strip()),
            "research_python": _research_python(values, real_start=environ is None),
            "model_cache_dir": path("HF_HUB_CACHE", Path(values.get("HF_HOME", "").strip() or Path.home() / ".cache" / "huggingface") / "hub")
            if environ is None or values.get("HF_HUB_CACHE") else None,
        }
        settings.update({key: value for key, value in overrides.items() if value is not None})
        if "host" in overrides and overrides["host"] is not None:
            settings["host"] = _loopback_host(str(overrides["host"]))
        if "ollama_url" in overrides and overrides["ollama_url"] is not None:
            settings["ollama_url"] = _ollama_url(str(overrides["ollama_url"]))
        return cls(**settings)  # type: ignore[arg-type]
