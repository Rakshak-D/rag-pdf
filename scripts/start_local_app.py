"""Start RAG-PDF: one local server for the interface, your documents and conversations.

    python scripts/start_local_app.py            # open http://127.0.0.1:5173
    python scripts/start_local_app.py --research # also serve the research workbench

The launcher keeps caches and temporary files inside this checkout, builds the
interface when it is missing or out of date, and stops cleanly on Ctrl+C.
Models run in Ollama (https://ollama.com); RAG-PDF starts even when Ollama is
not running yet and explains what to do in the interface.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def project_environment() -> None:
    """Route project-specific caches and temporary files into the checkout."""
    cache = ROOT / ".local-cache"
    temp = ROOT / ".local-temp"
    for directory in (cache, temp, ROOT / ".local-state", ROOT / "data" / "library"):
        directory.mkdir(parents=True, exist_ok=True)
    os.environ.update({
        "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp),
        "PYTHONPYCACHEPREFIX": str(cache / "pycache"),
        "PIP_CACHE_DIR": str(cache / "pip"),
        "npm_config_cache": str(cache / "npm"),
        "XDG_CACHE_HOME": str(cache / "xdg"),
        "HF_HOME": str(cache / "huggingface"),
        "TORCH_HOME": str(cache / "torch"),
        "TIKTOKEN_CACHE_DIR": str(cache / "tiktoken"),
        "PLAYWRIGHT_BROWSERS_PATH": str(FRONTEND / ".playwright"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "ANONYMIZED_TELEMETRY": "False",
    })


def _newest(paths: list[Path]) -> float:
    newest = 0.0
    for path in paths:
        if path.is_file():
            newest = max(newest, path.stat().st_mtime)
        elif path.is_dir():
            for item in path.rglob("*"):
                if item.is_file() and "node_modules" not in item.parts:
                    newest = max(newest, item.stat().st_mtime)
    return newest


def ensure_interface(force: bool = False) -> None:
    built = FRONTEND / "dist" / "index.html"
    sources = [FRONTEND / "src", FRONTEND / "public", FRONTEND / "index.html", FRONTEND / "research.html",
               FRONTEND / "package-lock.json", FRONTEND / "vite.config.ts"]
    if not force and built.is_file() and built.stat().st_mtime >= _newest(sources):
        return
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if npm is None:
        if built.is_file():
            print("Node.js was not found; using the existing interface build.")
            return
        raise SystemExit("RAG-PDF needs Node.js 22.13+ or 24 to build its interface once. Install it from https://nodejs.org and run this again.")
    if not (FRONTEND / "node_modules" / "vite").is_dir():
        print("Installing interface dependencies (first run only)…")
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=FRONTEND, check=True)
    print("Building the interface…")
    subprocess.run([npm, "run", "build:app"], cwd=FRONTEND, check=True)


def port_free(host: str, port: int) -> bool:
    with socket.socket() as sock:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def check_dependencies() -> None:
    missing = []
    for module in ("starlette", "uvicorn", "httpx", "pymupdf", "numpy"):
        try:
            __import__(module)
        except ImportError:
            missing.append(module)
    if missing:
        raise SystemExit(
            "Missing Python packages: " + ", ".join(missing) + ".\n"
            "Create the environment once:\n"
            "  python -m venv .venv\n"
            "  .venv\\Scripts\\python -m pip install -r requirements.txt   (Windows)\n"
            "  .venv/bin/python -m pip install -r requirements.txt       (macOS/Linux)\n"
            "then start RAG-PDF with that interpreter."
        )


def ollama_note(url: str) -> str:
    import httpx

    try:
        version = httpx.get(f"{url}/api/version", timeout=2, trust_env=False).json().get("version", "")
        return f"Ollama {version} is running at {url}."
    except Exception:
        return f"Ollama is not running at {url}. Start Ollama to chat and index documents; RAG-PDF will connect automatically."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start RAG-PDF")
    parser.add_argument("--port", type=int, default=int(os.environ.get("RAG_PDF_PORT", "5173")))
    parser.add_argument("--research", action="store_true", help="also serve the research workbench at /research/")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--rebuild", action="store_true", help="rebuild the interface even if it looks current")
    args = parser.parse_args(argv)

    project_environment()
    check_dependencies()
    ensure_interface(force=args.rebuild)
    if not port_free("127.0.0.1", args.port):
        print(f"Port {args.port} is already in use. RAG-PDF may already be running at http://127.0.0.1:{args.port}/ "
              f"— or start on another port with --port.", file=sys.stderr)
        return 2

    sys.path.insert(0, str(ROOT))
    os.environ["RAG_PDF_PORT"] = str(args.port)
    from backend.product.config import AppConfig, ConfigurationError
    from backend.product.server import create_app
    import uvicorn

    try:
        config = AppConfig.from_environment(research_enabled=True if args.research else None)
        app = create_app(config)
    except ConfigurationError as exc:
        print(f"RAG-PDF configuration error: {exc.code}", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{config.port}/"
    print(ollama_note(config.ollama_url))
    print(f"Library: {config.library_dir}")
    print(f"RAG-PDF is running at {url}  (press Ctrl+C to stop)")
    if args.research:
        print(f"Research workbench: {url}research/")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    server = uvicorn.Server(uvicorn.Config(app, host=config.host, port=config.port, log_level="warning",
                                           access_log=False, timeout_graceful_shutdown=10))
    started = time.monotonic()
    server.run()
    print(f"RAG-PDF stopped after {int(time.monotonic() - started)} s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
