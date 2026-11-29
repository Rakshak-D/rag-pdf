"""Background preparation of documents for search.

One worker thread processes documents in upload order:

1. read the PDF in the sandboxed worker (text, reading order, page geometry);
2. split pages into passages and store them with the full-text index;
3. embed the passages through Ollama in small batches and store the vectors.

Steps 2 and 3 are idempotent, so a restart simply resumes queued work. While
Ollama or the embedding model is unavailable, documents wait instead of
failing, and resume automatically when the model becomes available.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import shutil
import threading
import time
from typing import Any, Callable

import numpy as np

from .chunking import chunk_document, page_text
from .config import AppConfig
from .db import Database, dumps, loads, now
from .ollama import OllamaClient, OllamaError, embedding_prefixes
from .sandbox import SandboxError, run_worker
from .settings import SettingsStore, pick_embedding_model


LOGGER = logging.getLogger(__name__)
EMBED_BATCH = 32
_WAITING_CODES = {"ollama_unreachable", "ollama_timeout", "embedding_model_unavailable", "insufficient_memory"}
_RETRY_WAIT_SECONDS = 15.0


@dataclass
class _Current:
    document_id: str
    cancel: threading.Event


class Indexer:
    def __init__(self, db: Database, config: AppConfig, ollama: OllamaClient, settings: SettingsStore,
                 on_change: Callable[[], None] | None = None) -> None:
        self._db = db
        self._config = config
        self._ollama = ollama
        self._settings = settings
        self._on_change = on_change or (lambda: None)
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._current: _Current | None = None
        self._idle = threading.Event()
        self._idle.set()
        self._thread: threading.Thread | None = None
        self._embedder_cache: tuple[float, str | None] = (0.0, None)

    # -- lifecycle -----------------------------------------------------
    def start(self) -> None:
        with self._db.transaction() as conn:
            # Work interrupted by a crash or shutdown is resumed from the start.
            conn.execute("UPDATE documents SET status='queued', stage=NULL, progress=0 WHERE status='processing'")
        self._clean_owned_temp()
        self._thread = threading.Thread(target=self._run, name="rag-pdf-indexer", daemon=True)
        self._thread.start()
        self.wake()

    def stop(self, timeout: float = 15.0) -> None:
        self._stop.set()
        with self._lock:
            if self._current is not None:
                self._current.cancel.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def wake(self) -> None:
        self._wake.set()

    def cancel(self, document_id: str, wait: float = 20.0) -> None:
        """Stop work on one document and wait until its worker has exited."""
        with self._lock:
            current = self._current
            if current is not None and current.document_id == document_id:
                current.cancel.set()
            else:
                current = None
        if current is not None:
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                with self._lock:
                    if self._current is None or self._current.document_id != document_id:
                        return
                time.sleep(0.05)

    def request_cancel(self, document_id: str) -> None:
        """User-initiated cancel: stop now and mark the document cancelled."""
        self.cancel(document_id)
        with self._db.transaction() as conn:
            conn.execute("UPDATE documents SET status='cancelled', stage=NULL, error_code=NULL, updated_at=? "
                         "WHERE id=? AND status IN ('queued','processing')", (now(), document_id))
        self._on_change()

    # -- queue ---------------------------------------------------------
    def _embedder(self) -> str | None:
        stamp, cached = self._embedder_cache
        if time.monotonic() - stamp < 5.0:
            return cached
        settings = self._settings.get()
        try:
            chosen = pick_embedding_model(self._ollama.list_models(), settings.embedding_model)
        except OllamaError:
            chosen = None
        if chosen and settings.embedding_model is None:
            # Pin the automatic choice so a later install never silently re-indexes.
            self._settings.update({"embedding_model": chosen})
        self._embedder_cache = (time.monotonic(), chosen)
        return chosen

    def invalidate_models(self) -> None:
        self._embedder_cache = (0.0, None)
        self.wake()

    def _next(self) -> tuple[str, str] | None:
        """Return (document_id, kind) of the next work item."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id, error_code, updated_at FROM documents WHERE status='queued' ORDER BY created_at LIMIT 50"
            ).fetchall()
            for candidate in row:
                waiting = candidate["error_code"] in _WAITING_CODES
                if not waiting or time.time() - float(candidate["updated_at"]) >= _RETRY_WAIT_SECONDS:
                    return candidate["id"], "full"
            embedder = self._embedder_cache[1]
            if embedder:
                stale = conn.execute(
                    "SELECT id FROM documents WHERE status='ready' AND chunk_count > 0 AND "
                    "(embedding_model IS NULL OR embedding_model != ?) ORDER BY created_at LIMIT 1",
                    (embedder,),
                ).fetchone()
                if stale is not None:
                    return stale["id"], "reembed"
        return None

    def _run(self) -> None:
        while not self._stop.is_set():
            self._embedder()
            item = self._next()
            if item is None:
                self._idle.set()
                self._wake.wait(timeout=_RETRY_WAIT_SECONDS / 3)
                self._wake.clear()
                continue
            self._idle.clear()
            document_id, kind = item
            cancel = threading.Event()
            with self._lock:
                self._current = _Current(document_id, cancel)
            try:
                self._process(document_id, kind, cancel)
            except Exception:  # pragma: no cover - defensive: a bug must not kill the worker
                LOGGER.exception("indexing failed unexpectedly")
                self._set(document_id, status="failed", stage=None, error_code="indexing_failed")
            finally:
                with self._lock:
                    self._current = None
                self._on_change()

    def wait_idle(self, timeout: float) -> bool:
        """Test helper: wait until the queue is drained."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.wake()
            if self._idle.wait(0.1) and self._next() is None and self._current is None:
                return True
        return False

    # -- processing ----------------------------------------------------
    def _set(self, document_id: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE documents SET {assignments} WHERE id = ?", (*fields.values(), document_id))
        self._on_change()

    def _exists(self, document_id: str) -> bool:
        with self._db.connect() as conn:
            return conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is not None

    def _process(self, document_id: str, kind: str, cancel: threading.Event) -> None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        if row is None:
            return
        if kind == "full":
            self._set(document_id, status="processing", stage="reading", progress=0.02, error_code=None)
            if not self._extract(row, cancel):
                return
        else:
            self._set(document_id, status="processing", stage="embedding", progress=0.15, error_code=None)
        self._embed(document_id, cancel)

    def _extract(self, row: Any, cancel: threading.Event) -> bool:
        document_id = row["id"]
        source = self._config.library_dir / f"{row['sha256']}.pdf"
        if not source.is_file():
            self._set(document_id, status="failed", stage=None, error_code="document_file_missing")
            return False
        work_dir = self._config.temp_dir / f"extract-{document_id}"
        try:
            result = run_worker(
                {"path": str(source), "max_pages": self._config.max_pages, "filename": row["filename"]},
                temp_dir=work_dir, timeout=self._config.extraction_timeout_seconds,
                memory_limit=self._config.extraction_memory_bytes, cancel=cancel,
            )
        except SandboxError as exc:
            if exc.code == "cancelled":
                if self._stop.is_set() and self._exists(document_id):
                    self._set(document_id, status="queued", stage=None, progress=0)
                return False
            self._set(document_id, status="failed", stage=None, error_code=exc.code)
            return False
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        if cancel.is_set() or not self._exists(document_id):
            return False
        if not result.get("ok"):
            self._set(document_id, status="failed", stage=None, error_code=str(result.get("error") or "extraction_failed"),
                      page_count=result.get("page_count"))
            return False

        pages = result["pages"]
        passages = chunk_document(pages)
        warnings = list(result.get("warnings", []))
        text_pages = sum(1 for page in pages if page.get("chars", 0) >= 20)
        scanned = sum(1 for page in pages if page.get("chars", 0) < 20 and page.get("image_coverage", 0) >= 0.4)
        if text_pages == 0:
            warnings.append("no_text_layer" if scanned else "no_text")
        elif scanned:
            warnings.append("some_pages_without_text")
        title = row["title"]
        if result.get("title") and title == _auto_title(row["filename"]):
            title = result["title"]
        with self._db.transaction() as conn:
            if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                return False
            conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            conn.execute("DELETE FROM pages WHERE document_id = ?", (document_id,))
            conn.executemany(
                "INSERT INTO pages(document_id, page, width, height, rotation, text) VALUES (?, ?, ?, ?, ?, ?)",
                [(document_id, page["page"], page["width"], page["height"], page["rotation"], page_text(page["blocks"]))
                 for page in pages],
            )
            conn.executemany(
                "INSERT INTO chunks(document_id, ordinal, page, text, rects) VALUES (?, ?, ?, ?, ?)",
                [(document_id, index, passage.page, passage.text, dumps(passage.rects)) for index, passage in enumerate(passages)],
            )
            conn.execute(
                "UPDATE documents SET page_count=?, text_page_count=?, chunk_count=?, warnings=?, title=?, "
                "embedding_model=NULL, stage='embedding', progress=0.15, updated_at=? WHERE id=?",
                (result["page_count"], text_pages, len(passages), dumps(sorted(set(warnings))), title, now(), document_id),
            )
        self._on_change()
        if not passages:
            self._set(document_id, status="ready", stage=None, progress=1.0, indexed_at=now())
            return False
        return True

    def _embed(self, document_id: str, cancel: threading.Event) -> None:
        model = self._embedder()
        if model is None:
            self._set(document_id, status="queued", stage=None, error_code="embedding_model_unavailable")
            return
        document_prefix, _ = embedding_prefixes(model)
        with self._db.connect() as conn:
            title = conn.execute("SELECT title FROM documents WHERE id = ?", (document_id,)).fetchone()
            rows = conn.execute("SELECT id, text FROM chunks WHERE document_id = ? ORDER BY ordinal", (document_id,)).fetchall()
        if title is None:
            return
        total = len(rows)
        for start in range(0, total, EMBED_BATCH):
            if cancel.is_set() or self._stop.is_set():
                if self._stop.is_set() and self._exists(document_id):
                    self._set(document_id, status="queued", stage=None)
                return
            batch = rows[start:start + EMBED_BATCH]
            inputs = [f"{document_prefix}{title['title']}\n{row['text']}" for row in batch]
            try:
                vectors = self._ollama.embed(model, inputs, keep_alive="2m")
            except OllamaError as exc:
                code = "embedding_model_unavailable" if exc.code == "model_not_installed" else exc.code
                if code in _WAITING_CODES:
                    self._set(document_id, status="queued", stage=None, error_code=code)
                else:
                    self._set(document_id, status="failed", stage=None, error_code=code)
                return
            matrix = np.asarray(vectors, dtype=np.float32)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            matrix = matrix / norms
            with self._db.transaction() as conn:
                if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                    return
                conn.executemany("UPDATE chunks SET embedding = ? WHERE id = ?",
                                 [(matrix[i].tobytes(), batch[i]["id"]) for i in range(len(batch))])
                conn.execute("UPDATE documents SET progress = ?, updated_at = ? WHERE id = ?",
                             (0.15 + 0.85 * min(1.0, (start + len(batch)) / total), now(), document_id))
            self._on_change()
        if cancel.is_set():
            return
        self._set(document_id, status="ready", stage=None, progress=1.0, embedding_model=model, indexed_at=now(), error_code=None)

    def _clean_owned_temp(self) -> None:
        """Remove leftovers of this application's own interrupted work only."""
        root = self._config.temp_dir
        if not root.is_dir():
            return
        for entry in root.iterdir():
            if entry.name.startswith(("upload-", "extract-")):
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    try:
                        entry.unlink()
                    except OSError:
                        pass


def _auto_title(filename: str) -> str:
    from .library import title_from_filename

    return title_from_filename(filename)


def warnings_of(row: Any) -> list[str]:
    return loads(row["warnings"], [])
