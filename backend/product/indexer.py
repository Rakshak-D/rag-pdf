"""Background preparation of documents for search.

One worker thread processes documents in upload order:

1. read the PDF in the sandboxed worker (text, reading order, page geometry);
2. split pages into passages and store them with the full-text index;
3. embed the passages through Ollama in small batches and store the vectors.

Steps 2 and 3 are idempotent, so a restart simply resumes queued work. While
Ollama or the embedding model is unavailable, documents wait instead of
failing, and resume automatically when the model becomes available.

With a picture model, a searchable document's figures are then listed and
embedded (see :mod:`picture_search`), a batch at a time, after any waiting
upload and behind any answer being written. That work never changes a
document's own state: a failure there leaves its text searchable.
"""

from __future__ import annotations

from dataclasses import dataclass
import base64
import logging
import shutil
import threading
import time
from typing import Any, Callable

from .chunking import chunk_document, page_text
from .config import AppConfig
from .db import Database, dumps, loads, now
from .embedding import ACTIVE_MODEL, PASSAGE_RECIPE, active_model, build_key, checked_vectors, register_space
from .ollama import OllamaError, embedding_prefixes
from .picture_search import PictureSearch, Target
from .providers import EmbeddingBackend
from .sandbox import SandboxError, run_worker
from .settings import SettingsStore, pick_embedding_model


LOGGER = logging.getLogger(__name__)
EMBED_BATCH = 32
_WAITING_CODES = {"ollama_unreachable", "ollama_timeout", "embedding_model_unavailable", "insufficient_memory"}
_RETRY_WAIT_SECONDS = 15.0
# Version of the per-document details (outline and cover) the reader expects.
# Documents prepared before details existed are brought up to date in the
# background, one at a time, when nothing else is waiting.
DETAILS_VERSION = 1
# The longest picture indexing steps aside for an answer before taking its next batch anyway.
_MAX_YIELD_SECONDS = 45.0


@dataclass
class _Current:
    document_id: str
    cancel: threading.Event


class Indexer:
    def __init__(self, db: Database, config: AppConfig, ollama: EmbeddingBackend, settings: SettingsStore,
                 on_change: Callable[[], None] | None = None, pictures: PictureSearch | None = None,
                 foreground: Callable[[], bool] | None = None) -> None:
        self._db = db
        self._pictures = pictures
        self._foreground = foreground or (lambda: False)
        # The picture model being built, as of the last look at the installed models.
        self._visual_target: Target | None = None
        self._figure_work: Target | None = None
        self._models: list[Any] = []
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
        self._build: tuple[str, str] | None = None
        self._rebuild_after = 0.0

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
        deadline = time.monotonic() + timeout
        self._stop.set()
        with self._lock:
            if self._current is not None:
                self._current.cancel.set()
        self._wake.set()
        if self._pictures is not None:
            self._pictures.stop(max(0.0, deadline - time.monotonic()))
        if self._thread is not None:
            self._thread.join(max(0.0, deadline - time.monotonic()))

    @property
    def busy(self):
        with self._lock:
            return self._current is not None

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
        if settings.keyword_only:
            self._build = None
            self._models = []
            self._embedder_cache = (time.monotonic(), None)
            return None
        try:
            self._models = self._ollama.list_models()
            chosen = pick_embedding_model(self._models, settings.embedding_model)
            if chosen is None and settings.embedding_model:
                self._models = self._ollama.list_models(fresh=True)
                chosen = pick_embedding_model(self._models, settings.embedding_model)
            manifest = next((model.digest for model in self._models if model.name == chosen), None)
            self._build = (chosen, manifest or self._ollama.embedding_digest(chosen)) if chosen else None
        except OllamaError:
            chosen = None
            self._build = None
            self._models = []
        if chosen and settings.embedding_model is None:
            # Pin the automatic choice so a later install never silently re-indexes.
            self._settings.update({"embedding_model": chosen})
        self._embedder_cache = (time.monotonic(), chosen)
        return chosen

    def invalidate_models(self) -> None:
        self._embedder_cache = (0.0, None)
        self._rebuild_after = 0.0
        if self._pictures is not None:
            self._pictures.retry_now()
        self.wake()

    # -- pictures --------------------------------------------------------
    def _stale_passages(self) -> bool:
        """Whether any searchable document's passages are not yet in the chosen passage model's space."""
        if not self._build:
            return False
        key = build_key(*self._build, PASSAGE_RECIPE) + ":%"
        with self._db.connect() as conn:
            return conn.execute("SELECT 1 FROM documents WHERE status='ready' AND chunk_count > 0 AND "
                                "COALESCE(embedding_key, '') NOT LIKE ? LIMIT 1", (key,)).fetchone() is not None

    def _plan_pictures(self) -> None:
        """Decide the picture model to build, and switch or retire the index when that can happen alone."""
        if self._pictures is None or not self._models:
            self._visual_target = None
            return
        try:
            self._visual_target = self._pictures.target(self._models, self.wake)
            self._pictures.advance(self._models, self._visual_target, text_switch_pending=self._stale_passages())
        except OllamaError as exc:
            self._pictures.fail(exc.code, exc.message)
            self._visual_target = None

    def _pictures_hold_switch(self) -> bool:
        """A passage switch waits while the picture index that goes with it is unfinished, so both
        halves of a new configuration appear together."""
        if self._pictures is None or not self._models:
            return False
        choice = self._pictures.choice(self._models)
        if choice.problem is not None:
            return True  # the chosen configuration cannot be built: keep the one in use
        if choice.model is None:
            return False
        target = self._visual_target
        if target is None:
            return True  # a picture model was chosen but cannot be used yet
        return target != self._pictures.stored_active() and not self._pictures.ready_to_activate(target)

    def _yield_to_foreground(self) -> None:
        deadline = time.monotonic() + _MAX_YIELD_SECONDS
        while self._foreground() and time.monotonic() < deadline and not self._stop.is_set():
            with self._lock:
                if self._current is not None and self._current.cancel.is_set():
                    return
            time.sleep(0.2)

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
            build = self._build
            if build and time.monotonic() >= self._rebuild_after and not (self._stale_passages() and self._pictures_hold_switch()):
                key = build_key(*build, PASSAGE_RECIPE) + ":%"
                stale = conn.execute(
                    "SELECT id FROM documents WHERE status='ready' AND chunk_count > 0 AND "
                    "COALESCE(embedding_key, '') NOT LIKE ? "
                    "ORDER BY EXISTS (SELECT 1 FROM chunks c JOIN staged_embeddings s ON s.chunk_id=c.id "
                    "WHERE c.document_id=documents.id AND s.build_key LIKE ?), created_at LIMIT 1",
                    (key, key),
                ).fetchone()
                if stale is not None:
                    return stale["id"], "reembed"
        if self._pictures is not None and self._models:
            work = self._pictures.next_work(self._models, self._visual_target)
            if work is not None:
                self._figure_work = work[1]
                return work[0], "figures"
        with self._db.connect() as conn:
            missing = conn.execute(
                "SELECT id FROM documents WHERE status='ready' AND details_version < ? ORDER BY created_at DESC LIMIT 1",
                (DETAILS_VERSION,),
            ).fetchone()
            if missing is not None:
                return missing["id"], "details"
        return None

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._db.connect() as conn:
                has_documents = conn.execute("SELECT 1 FROM documents LIMIT 1").fetchone() is not None
            item = None
            if has_documents:
                self._embedder()
                self._plan_pictures()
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
                if self._stop.is_set():
                    break
                self._current = _Current(document_id, cancel)
            try:
                self._process(document_id, kind, cancel)
            except Exception:  # pragma: no cover - defensive: a bug must not kill the worker
                LOGGER.exception("indexing failed unexpectedly")
                if kind == "figures":
                    self._pictures.fail("indexing_failed", "Picture indexing stopped unexpectedly. It will be tried again.")
                elif kind == "reembed":
                    self._rebuild_after = time.monotonic() + _RETRY_WAIT_SECONDS
                else:
                    self._set(document_id, status="failed", stage=None, error_code="indexing_failed")
            finally:
                with self._lock:
                    self._current = None
                self._on_change()

    def wait_idle(self, timeout: float) -> bool:
        """Test helper: wait until the queue is drained."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._embedder_cache = (0.0, None)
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
        if kind == "figures":
            self._pictures.build(document_id, self._figure_work, cancel, self._yield_to_foreground)
            return
        if kind == "details":
            self._details(row, cancel)
            return
        if kind == "full":
            self._set(document_id, status="processing", stage="reading", progress=0.02, error_code=None)
            if not self._extract(row, cancel):
                return
        self._embed(document_id, cancel, rebuild=kind == "reembed")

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
            _store_details(conn, document_id, result)
        self._on_change()
        if not passages:
            self._set(document_id, status="ready", stage=None, progress=1.0, indexed_at=now())
            return False
        return True

    def _embed(self, document_id: str, cancel: threading.Event, *, rebuild: bool = False) -> None:
        try:
            if rebuild:
                model = self._embedder()
            else:
                settings = self._settings.get()
                if settings.keyword_only:
                    with self._db.transaction() as conn:
                        conn.execute("UPDATE documents SET status='ready', stage=NULL, progress=1, indexed_at=?, "
                                     "updated_at=?, embedding_key=NULL WHERE id=? AND status='processing'",
                                     (now(), now(), document_id))
                    self._on_change()
                    return
                desired = settings.embedding_model
                model = active_model(self._db, self._ollama.list_models(), desired) or self._embedder()
        except OllamaError:
            model = None
        if model is None:
            if not rebuild and not cancel.is_set() and not self._stop.is_set():
                self._set(document_id, status="queued", stage=None, error_code="embedding_model_unavailable")
            return
        document_prefix, _ = embedding_prefixes(model)
        with self._db.connect() as conn:
            title = conn.execute("SELECT title FROM documents WHERE id = ?", (document_id,)).fetchone()
            rows = conn.execute("SELECT id, text FROM chunks WHERE document_id = ? ORDER BY ordinal", (document_id,)).fetchall()
        if title is None:
            return
        total = len(rows)
        staged = []
        dimension = 0
        try:
            digest = self._ollama.embedding_digest(model)
            key = build_key(model, digest, PASSAGE_RECIPE)
            # Going back to the previous model: its vectors were kept and are used again.
            archived = self._archived(document_id, key) if rebuild else {}
            if archived:
                dimension = len(next(iter(archived.values()))) // 4
                staged.extend(archived.items())
                rows = [row for row in rows if row["id"] not in archived]
                total = len(rows)
            for start in range(0, total, EMBED_BATCH):
                if cancel.is_set() or self._stop.is_set():
                    return
                batch = rows[start:start + EMBED_BATCH]
                inputs = [f"{document_prefix}{title['title']}\n{row['text']}" for row in batch]
                matrix = checked_vectors(self._ollama, model, digest, inputs, keep_alive="2m")
                if cancel.is_set() or self._stop.is_set():
                    return
                if dimension not in (0, matrix.shape[1]):
                    raise OllamaError("invalid_embeddings", "The embedding dimensions changed during the build.")
                dimension = matrix.shape[1]
                staged.extend((row["id"], matrix[i].tobytes()) for i, row in enumerate(batch))
                if not rebuild:
                    self._set(document_id, progress=0.15 + 0.85 * min(1.0, (start + len(batch)) / total))
            if cancel.is_set() or self._stop.is_set():
                return
            self._publish_embeddings(document_id, model, digest, f"{key}:{dimension}", staged, rebuild, cancel)
        except OllamaError as exc:
            if cancel.is_set() or self._stop.is_set():
                return
            if rebuild:
                LOGGER.warning("Keeping the previous passage index after rebuild failure: %s", exc.code)
                self._rebuild_after = (float("inf") if model.startswith("cloud:")
                                       else time.monotonic() + _RETRY_WAIT_SECONDS)
            else:
                code = "embedding_model_unavailable" if exc.code == "model_not_installed" else exc.code
                self._set(document_id, status="queued" if code in _WAITING_CODES else "failed", stage=None, error_code=code)

    def _archived(self, document_id: str, fingerprint: str) -> dict[int, bytes]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT a.chunk_id, a.embedding, a.space_key FROM passage_archive a JOIN chunks c ON c.id = a.chunk_id "
                                "WHERE c.document_id = ? AND a.space_key LIKE ?", (document_id, fingerprint + ":%")).fetchall()
        if len({row["space_key"] for row in rows}) > 1:
            return {}
        return {row["chunk_id"]: row["embedding"] for row in rows}

    def _publish_embeddings(self, document_id: str, model: str, digest: str, key: str, vectors: list[tuple[int, bytes]],
                            rebuild: bool, cancel: threading.Event) -> None:
        # Decided before the transaction: the picture index that belongs to the new configuration.
        pictures = self._picture_switch() if rebuild else None
        with self._db.transaction() as conn:
            current = conn.execute("SELECT status FROM documents WHERE id=?", (document_id,)).fetchone()
            if current is None or cancel.is_set() or self._stop.is_set():
                return
            if not rebuild:
                conn.executemany("UPDATE chunks SET embedding=? WHERE id=?", ((blob, chunk) for chunk, blob in vectors))
                conn.execute("UPDATE documents SET status='ready', stage=NULL, progress=1, embedding_model=?, "
                             "embedding_key=?, indexed_at=?, updated_at=?, error_code=NULL WHERE id=?",
                             (model, key, now(), now(), document_id))
                register_space(conn, key, "passage", model, digest, PASSAGE_RECIPE)
                conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES (?,?)", (ACTIVE_MODEL, dumps(model)))
                if self._settings.get().embedding_model == model:
                    conn.execute("UPDATE settings SET value=? WHERE key=? AND NOT EXISTS ("
                                 "SELECT 1 FROM documents WHERE status='ready' AND chunk_count>0 "
                                 "AND COALESCE(embedding_key,'') != ?)", (dumps(model), ACTIVE_MODEL, key))
                return
            selected = self._settings.get()
            if selected.keyword_only or selected.embedding_model != model or current["status"] != "ready":
                return
            prefix = key.rsplit(":", 1)[0] + ":%"
            if conn.execute("SELECT 1 FROM staged_embeddings WHERE build_key LIKE ? AND build_key != ? LIMIT 1",
                            (prefix, key)).fetchone():
                conn.execute("DELETE FROM staged_embeddings WHERE build_key LIKE ?", (prefix,))
                self._rebuild_after = time.monotonic() + _RETRY_WAIT_SECONDS
                return
            conn.executemany("INSERT OR REPLACE INTO staged_embeddings VALUES (?,?,?)",
                             ((chunk, key, blob) for chunk, blob in vectors))
            incomplete = conn.execute(
                "SELECT 1 FROM chunks c JOIN documents d ON d.id=c.document_id "
                "LEFT JOIN staged_embeddings s ON s.chunk_id=c.id AND s.build_key=? "
                "WHERE d.status='ready' AND COALESCE(d.embedding_key,'') != ? AND s.chunk_id IS NULL LIMIT 1",
                (key, key),
            ).fetchone()
            if incomplete:
                return
            if pictures is not None and not pictures[0]:
                return  # the picture half of this configuration is not ready yet
            register_space(conn, key, "passage", model, digest, PASSAGE_RECIPE)
            # Keep exactly the generation being replaced, so switching back needs no model at all.
            conn.execute("DELETE FROM passage_archive")
            conn.execute("INSERT INTO passage_archive(chunk_id, space_key, embedding) "
                         "SELECT c.id, d.embedding_key, c.embedding FROM chunks c JOIN documents d ON d.id = c.document_id "
                         "WHERE c.id IN (SELECT chunk_id FROM staged_embeddings WHERE build_key=?) "
                         "AND c.embedding IS NOT NULL AND d.embedding_key IS NOT NULL", (key,))
            conn.execute("UPDATE chunks SET embedding=(SELECT embedding FROM staged_embeddings s WHERE s.chunk_id=chunks.id) "
                         "WHERE id IN (SELECT chunk_id FROM staged_embeddings WHERE build_key=?)", (key,))
            conn.execute("UPDATE documents SET embedding_model=?, embedding_key=?, indexed_at=?, updated_at=? "
                         "WHERE status='ready' AND chunk_count>0", (model, key, now(), now()))
            conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (ACTIVE_MODEL, dumps(model)))
            conn.execute("DELETE FROM staged_embeddings")
            if pictures is not None:
                self._pictures.write_active(conn, pictures[1])

    def _picture_switch(self) -> tuple[bool, Target | None] | None:
        """(ready, picture index to activate with the new passage index), or None without picture search."""
        if self._pictures is None or not self._models:
            return None
        choice = self._pictures.choice(self._models)
        if choice.problem is not None:
            return False, None
        if choice.model is None:
            return True, None
        target = self._visual_target
        if target is None:
            return False, None
        if target == self._pictures.stored_active():
            return True, target
        return self._pictures.ready_to_activate(target), target

    def _details(self, row: Any, cancel: threading.Event) -> None:
        """Add the outline and cover to a document prepared before they existed."""
        document_id = row["id"]
        source = self._config.library_dir / f"{row['sha256']}.pdf"
        result: dict[str, Any] = {}
        if source.is_file():
            work_dir = self._config.temp_dir / f"extract-{document_id}"
            try:
                result = run_worker(
                    {"path": str(source), "max_pages": self._config.max_pages, "filename": row["filename"], "mode": "details"},
                    temp_dir=work_dir, timeout=self._config.extraction_timeout_seconds,
                    memory_limit=self._config.extraction_memory_bytes, cancel=cancel,
                )
            except SandboxError as exc:
                if exc.code == "cancelled":
                    return  # shutdown or removal; tried again later
                result = {}
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
        with self._db.transaction() as conn:
            if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                return
            # Recorded even when reading failed, so a broken file is not retried forever.
            _store_details(conn, document_id, result if result.get("ok") else {})
        self._on_change()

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


def _clean_outline(raw: Any, page_count: int | None) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return entries
    for item in raw[:400]:
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title", "")).split())[:200]
        page, level = item.get("page"), item.get("level", 0)
        if not title or not isinstance(page, int) or page < 1 or (page_count and page > page_count):
            continue
        entry: dict[str, Any] = {"title": title, "page": page, "level": max(0, min(int(level) if isinstance(level, int) else 0, 3))}
        rect = item.get("rect")
        if isinstance(rect, list) and len(rect) == 4 and all(isinstance(v, (int, float)) for v in rect):
            entry["rect"] = [float(v) for v in rect]
        entries.append(entry)
    return entries


def _store_details(conn: Any, document_id: str, result: dict[str, Any]) -> None:
    """Store the outline and cover reported by the worker (both optional)."""
    count = conn.execute("SELECT page_count FROM documents WHERE id = ?", (document_id,)).fetchone()
    outline = _clean_outline(result.get("outline"), count[0] if count else None)
    source = result.get("outline_source") if outline and result.get("outline_source") in {"bookmarks", "headings"} else None
    conn.execute("UPDATE documents SET outline = ?, outline_source = ?, details_version = ? WHERE id = ?",
                 (dumps(outline), source, DETAILS_VERSION, document_id))
    conn.execute("DELETE FROM document_covers WHERE document_id = ?", (document_id,))
    cover = result.get("cover")
    if isinstance(cover, str) and len(cover) < 600_000:
        try:
            image = base64.b64decode(cover, validate=True)
        except ValueError:
            image = b""
        if image.startswith(b"\xff\xd8\xff"):
            conn.execute("INSERT INTO document_covers(document_id, image, media_type) VALUES (?, ?, 'image/jpeg')",
                         (document_id, image))


def _auto_title(filename: str) -> str:
    from .library import title_from_filename

    return title_from_filename(filename)


def warnings_of(row: Any) -> list[str]:
    return loads(row["warnings"], [])
