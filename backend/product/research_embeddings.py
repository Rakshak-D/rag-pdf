"""The optional research embedding providers: BGE Large (passages) and OpenCLIP ViT-L/14 (pictures).

Experimental, and off unless the application is told which research Python to use
(``RAG_PDF_RESEARCH_PYTHON``, or the checkout's ``rag-env`` for a normal start). Nothing is
imported or loaded until one of these models is chosen: the models run in a separate process
(:mod:`research_embed_worker`) that is started on first use and ended after a few idle minutes,
which returns all its memory. Only weights already in the local Hugging Face cache are used.
"""

from __future__ import annotations

from collections import deque
import ctypes
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from typing import Any

from .ollama import ModelInfo, OllamaError


BGE = "research:bge-large-en-v1.5"
OPENCLIP = "research:openclip-vit-l-14"
_MODELS = {
    BGE: ("models--BAAI--bge-large-en-v1.5", ModelInfo(BGE, 1_340_000_000, "research", "335M", "F32", ("embedding",), 512)),
    OPENCLIP: ("models--laion--CLIP-ViT-L-14-laion2B-s32B-b82K",
               ModelInfo(OPENCLIP, 1_710_000_000, "research", "428M", "F32", ("image-embedding",), 77)),
}
# Measured on the development laptop: a run with both models took free memory from 3,782 MB down to
# 411 MB (about 3.4 GB), and one that started lower reached 146 MB. Below this, nothing is loaded and
# the user is told why.
MINIMUM_AVAILABLE_BYTES = 3500 * 1024 * 1024
IDLE_SECONDS = 240.0
_LOAD_TIMEOUT = 240.0
_BATCH = 16
_WORKER = Path(__file__).with_name("research_embed_worker.py")


def available_memory() -> int | None:
    """Free system memory in bytes, or None where it cannot be asked."""
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total", "avail", "page_total", "page_avail", "virtual", "virtual_avail", "extra")]
        status = Status()
        status.length = ctypes.sizeof(status)
        return int(status.avail) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return None


class ResearchEmbeddings:
    def __init__(self, python: Path, hub_cache: Path, temp_dir: Path, *, command: list[str] | None = None) -> None:
        self._python = Path(python)
        self._hub = Path(hub_cache)
        self._temp = Path(temp_dir)
        self._command = command
        self._lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None
        self._replies: queue.Queue[str | None] = queue.Queue()
        self._errors: deque[str] = deque(maxlen=30)
        self._idle: threading.Timer | None = None

    def _snapshot(self, model: str) -> str | None:
        folder = self._hub / _MODELS[model][0]
        try:
            commit = (folder / "refs" / "main").read_text("utf-8").strip()
        except OSError:
            return None
        return commit if commit and (folder / "snapshots" / commit).is_dir() else None

    def list_models(self) -> list[ModelInfo]:
        """The research models that could run here: the interpreter exists and the weights are cached."""
        if not self._python.is_file():
            return []
        return [info for name, (_folder, info) in _MODELS.items() if self._snapshot(name)]

    def embedding_digest(self, model: str) -> str:
        commit = self._snapshot(model) if model in _MODELS else None
        if commit is None or not self._python.is_file():
            raise OllamaError("embedding_model_unavailable", "The research model's files are not in the local cache.")
        return hashlib.sha256(f"{model}@{commit}".encode()).hexdigest()

    def embed(self, model: str, inputs: list[str], *, keep_alive: str = "2m") -> list[list[float]]:
        if model not in _MODELS:
            raise OllamaError("embedding_model_unavailable", "Unknown research model.")
        return self._batched("clip_text" if model == OPENCLIP else "text", inputs)

    def embed_images(self, model: str, images: list[str], *, keep_alive: str = "2m") -> list[list[float]]:
        if model != OPENCLIP:
            raise OllamaError("model_cannot_embed", "This research model embeds text only.", 501)
        return self._batched("images", images)

    def _batched(self, op: str, inputs: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(inputs), _BATCH):
            out.extend(self._call(op, inputs[start:start + _BATCH]))
        return out

    # -- the worker process ------------------------------------------------
    def _spawn(self) -> subprocess.Popen[str]:
        free = available_memory()
        if free is not None and free < MINIMUM_AVAILABLE_BYTES:
            raise OllamaError("insufficient_memory", "There is not enough free memory to load the research models. "
                              "Close other applications, or choose an Ollama embedding model in Settings.")
        environment = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_CACHE": str(self._hub),
                       "PYTHONDONTWRITEBYTECODE": "1", "TOKENIZERS_PARALLELISM": "false"}
        command = self._command or [str(self._python), "-B", "-X", "utf8", str(_WORKER)]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", env=environment, creationflags=flags)
        replies: queue.Queue[str | None] = queue.Queue()

        def read_replies() -> None:
            for line in process.stdout:  # type: ignore[union-attr]
                replies.put(line)
            replies.put(None)

        def drain_errors() -> None:
            for line in process.stderr:  # type: ignore[union-attr]
                self._errors.append(line.rstrip())

        threading.Thread(target=read_replies, daemon=True).start()
        threading.Thread(target=drain_errors, daemon=True).start()
        self._replies = replies
        return process

    def _call(self, op: str, inputs: list[str]) -> list[list[float]]:
        with self._lock:
            if self._idle is not None:
                self._idle.cancel()
                self._idle = None
            if self._process is None or self._process.poll() is not None:
                self._temp.mkdir(parents=True, exist_ok=True)
                try:
                    self._process = self._spawn()
                except OSError as exc:
                    raise OllamaError("embedding_model_unavailable", "The research Python could not be started.") from exc
            try:
                self._process.stdin.write(json.dumps({"op": op, "inputs": inputs, "temp": str(self._temp)}) + "\n")  # type: ignore[union-attr]
                self._process.stdin.flush()  # type: ignore[union-attr]
                line = self._replies.get(timeout=_LOAD_TIMEOUT)
            except (OSError, queue.Empty) as exc:
                self._stop_process()
                raise OllamaError("model_error", "The research embedding process stopped responding.") from exc
            if line is None:
                self._stop_process()
                raise OllamaError("model_error", "The research embedding process ended unexpectedly.")
            self._idle = threading.Timer(IDLE_SECONDS, self.close)
            self._idle.daemon = True
            self._idle.start()
        try:
            reply = json.loads(line)
        except ValueError as exc:
            raise OllamaError("model_error", "The research embedding process sent an unreadable reply.") from exc
        if not reply.get("ok"):
            code = str(reply.get("error") or "model_error")
            raise OllamaError(code, "The research model could not run. See the application log.")
        return reply["embeddings"]

    def _stop_process(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.stdin.close()  # type: ignore[union-attr]
            process.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=10)

    def close(self) -> None:
        with self._lock:
            if self._idle is not None:
                self._idle.cancel()
                self._idle = None
            self._stop_process()

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None


__all__: list[Any] = ["BGE", "OPENCLIP", "ResearchEmbeddings", "available_memory"]
