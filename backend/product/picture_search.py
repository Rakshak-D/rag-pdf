"""The picture index: what it should be, what retrieval may use, and when one replaces the other.

* The **chosen** picture model follows from the settings (:func:`settings.pick_visual_model`). It is
  built only after it passes the shared-space test.
* The **active** one, stored as ``index.visual``, is the only one retrieval uses. A replacement is
  built beside it and becomes active in one transaction, when every figure of every searchable
  document has a vector in it (or a recorded reason why it cannot). With nothing active there is
  nothing to protect, so the first index is used while it is still being built.
* When the passage model changes too, pictures are built first and both switch in the same
  transaction (see the indexer), so a half-applied configuration is never used.
* Vectors of the previously active model are kept, so going back to it builds nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
import threading
import time
from typing import Any

from .db import Database, dumps, loads
from .embedding import ACTIVE_MODEL, ACTIVE_VISUAL, IMAGE_RECIPE, build_key
from .figures import VERSION, FigureIndex
from .library import LibraryError
from .ollama import ModelInfo, OllamaError
from .providers import Calibration, EmbeddingBackend, SharedSpaceChecks, calibration_for
from .settings import SettingsStore, VisualChoice, pick_embedding_model, pick_visual_model


LOGGER = logging.getLogger(__name__)
RETRY_SECONDS = 30.0
_SCAN_ATTEMPTS = 2

PROBLEMS = {
    "text_model_missing": "The search model is not installed.",
    "model_not_multimodal": "The chosen search model cannot embed pictures. Choose a multimodal model, or another way of searching.",
    "visual_model_unset": "Choose a picture model.",
    "visual_model_missing": "The chosen picture model is not installed.",
    "model_cannot_see": "The chosen picture model cannot embed pictures.",
    "visual_model_unqualified": "The picture model could not match test pictures with their descriptions, so it is not used.",
}


@dataclass(frozen=True)
class Target:
    model: str
    digest: str


class PictureSearch:
    def __init__(self, db: Database, backend: EmbeddingBackend, settings: SettingsStore, figures: FigureIndex) -> None:
        self._db = db
        self._backend = backend
        self._settings = settings
        self.figures = figures
        self._qualification_stop = threading.Event()
        self.checks = SharedSpaceChecks(db, backend, self._qualification_stop.is_set)
        self._lock = threading.Lock()
        self._failure: tuple[str, str] | None = None
        self._retry_at = 0.0
        self._qualification_thread: threading.Thread | None = None
        self._qualification_epoch = 0
        self._scan_failures: dict[str, int] = {}

    # -- what is wanted and what is in use -----------------------------------
    def choice(self, models: list[ModelInfo]) -> VisualChoice:
        settings = self._settings.get()

        def calibrated(name: str) -> bool:
            try:
                manifest = next((model.digest for model in models if model.name == name), None)
                return calibration_for(name, manifest or self._backend.embedding_digest(name)) is not None
            except OllamaError:
                return False

        return pick_visual_model(models, settings, pick_embedding_model(models, settings.embedding_model), calibrated)

    def target(self, models: list[ModelInfo], wake: Callable[[], None]) -> Target | None:
        """The picture model to build, once it has passed the shared-space test; None when there is
        none or it cannot be used (see :meth:`status`)."""
        if self._qualification_stop.is_set():
            return None
        choice = self.choice(models)
        if choice.model is None:
            if choice.problem is None:
                self.clear_failure()
            return None
        try:
            manifest = next((model.digest for model in models if model.name == choice.model), None)
            digest = manifest or self._backend.embedding_digest(choice.model)
            known = self.checks.known(choice.model, digest)
        except OllamaError as exc:
            self.fail(exc.code, exc.message)
            return None
        if known is True:
            return Target(choice.model, digest)
        if known is False:
            self.fail("visual_model_unqualified")
        elif self._searchable():
            with self._lock:
                if (self._qualification_thread is None and not self._qualification_stop.is_set()
                        and time.monotonic() >= self._retry_at):
                    self._qualification_thread = threading.Thread(
                        target=self._qualify, args=(choice.model, digest, self._qualification_epoch, wake),
                        name="picture-qualification", daemon=True,
                    )
                    self._qualification_thread.start()
        return None

    def stop(self, timeout: float) -> None:
        """Stop scheduling qualification and give the in-flight request time to unwind."""
        with self._lock:
            self._qualification_stop.set()
            thread = self._qualification_thread
        if thread is not None:
            thread.join(timeout)

    def _qualify(self, model: str, digest: str, epoch: int, wake: Callable[[], None]) -> None:
        failure = None
        try:
            self.checks.qualify(model, digest)
        except OllamaError as exc:
            failure = (exc.code, exc.message)
        except Exception:
            if not self._qualification_stop.is_set():
                LOGGER.exception("Picture qualification failed")
            failure = ("visual_qualification_failed", "Picture qualification could not finish.")
        finally:
            self._db.close()
            with self._lock:
                stopping = self._qualification_stop.is_set()
                if failure is not None and epoch == self._qualification_epoch and not stopping:
                    self._record_failure(*failure)
                self._qualification_thread = None
            if not stopping:
                wake()

    def stored_active(self) -> Target | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (ACTIVE_VISUAL,)).fetchone()
        value = loads(row["value"], None) if row else None
        if isinstance(value, dict) and isinstance(value.get("model"), str) and isinstance(value.get("digest"), str):
            return Target(value["model"], value["digest"])
        return None

    def usable(self) -> dict[str, str] | None:
        """The active index retrieval may use now: its model must still be exactly the one that built
        it, because a question embedded by other weights cannot be compared with its vectors."""
        active = self.stored_active()
        if active is None:
            return None
        try:
            if (self._backend.current_digest(active.model) != active.digest
                    or self.checks.known(active.model, active.digest) is not True):
                return None
        except OllamaError:
            return None
        return {"model": active.model, "digest": active.digest}

    @staticmethod
    def calibration(visual: dict[str, str] | None) -> Calibration | None:
        return calibration_for(visual["model"], visual["digest"]) if visual else None

    # -- progress --------------------------------------------------------------
    def _searchable(self) -> list[str]:
        with self._db.connect() as conn:
            return [row["id"] for row in conn.execute("SELECT id FROM documents WHERE status = 'ready' ORDER BY created_at")]

    def _listed(self) -> set[str]:
        with self._db.connect() as conn:
            return {row["document_id"] for row in conn.execute("SELECT document_id FROM figure_scans WHERE version = ?", (VERSION,))}

    def _missing_counts(self, target: Target) -> dict[str, int]:
        """Listed figures with no vector or recorded failure in this model's picture space."""
        prefix = build_key(target.model, target.digest, IMAGE_RECIPE) + ":%"
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT f.document_id AS id, COUNT(*) AS n FROM document_figures f JOIN documents d ON d.id = f.document_id "
                "WHERE d.status = 'ready' AND NOT EXISTS (SELECT 1 FROM figure_vectors v WHERE v.document_id = f.document_id "
                "AND v.region_key = f.region_key AND v.space_key LIKE ?) GROUP BY f.document_id", (prefix,)).fetchall()
        return {row["id"]: row["n"] for row in rows}

    def pending(self, target: Target) -> list[str]:
        """Searchable documents still to be listed or embedded for ``target``, oldest first."""
        listed, missing = self._listed(), self._missing_counts(target)
        return [document for document in self._searchable()
                if (document not in listed or document in missing) and self._scan_failures.get(document, 0) < _SCAN_ATTEMPTS]

    def preparing(self, document_ids: set[str], visual: dict[str, str] | None, models: list[ModelInfo]) -> bool:
        """Whether an incomplete picture index could make this search miss results."""
        if visual is not None:
            return bool(document_ids.intersection(self.pending(Target(visual["model"], visual["digest"]))))
        with self._lock:
            failed = self._failure is not None
        return bool(document_ids and not failed and self.choice(models).model)

    def next_work(self, models: list[ModelInfo], target: Target | None) -> tuple[str, Target] | None:
        """The next document to prepare: first for the model being built, then keeping the active
        index complete for documents added while a replacement is built."""
        if time.monotonic() < self._retry_at:
            return None
        wanted = [target] if target else []
        usable = None if target is not None and target == self.stored_active() else self.usable()
        if usable and (target is None or usable["model"] != target.model or usable["digest"] != target.digest):
            wanted.append(Target(usable["model"], usable["digest"]))
        for item in wanted:
            waiting = self.pending(item)
            if waiting:
                return waiting[0], item
        return None

    def build(self, document_id: str, target: Target, cancel: threading.Event, pause: Any) -> None:
        """Prepare one document's pictures. A failure leaves the active index and the passages as they are."""
        try:
            if not self.figures.listed(document_id):
                try:
                    self.figures.ensure(document_id)
                except LibraryError as exc:
                    if exc.code == "busy":
                        return
                    self._scan_failures[document_id] = self._scan_failures.get(document_id, 0) + 1
                    LOGGER.warning("pictures of a document could not be listed: %s", exc.code)
                    return
            if self.figures.missing_images(document_id, target.model, target.digest):
                if not self.figures.build_images(document_id, target.model, target.digest, cancel, pause):
                    return
            self.clear_failure()
        except OllamaError as exc:
            LOGGER.warning("picture indexing is waiting: %s", exc.code)
            self.fail(exc.code, exc.message)
        except LibraryError as exc:
            if exc.code not in {"document_not_found", "busy", "cancelled"}:
                self.fail(exc.code, exc.message)

    def fail(self, code: str, message: str = "") -> None:
        with self._lock:
            self._record_failure(code, message)

    def _record_failure(self, code: str, message: str) -> None:
        self._failure = (code, PROBLEMS.get(code) or message or "Picture indexing could not continue.")
        self._retry_at = time.monotonic() + RETRY_SECONDS

    def clear_failure(self) -> None:
        with self._lock:
            self._failure = None
            self._retry_at = 0.0

    def retry_now(self) -> None:
        """Settings or installed models changed: try again at once."""
        self._backend.forget_digests()
        with self._lock:
            self._retry_at = 0.0
            self._failure = None
            self._qualification_epoch += 1
        self._scan_failures.clear()

    # -- cutover -----------------------------------------------------------------
    def ready_to_activate(self, target: Target) -> bool:
        return not self.pending(target)

    def write_active(self, conn: Any, target: Target | None) -> None:
        """Change the active picture index inside the caller's transaction."""
        previous = conn.execute("SELECT value FROM settings WHERE key = ?", (ACTIVE_VISUAL,)).fetchone()
        before = loads(previous["value"], None) if previous else None
        if target is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (ACTIVE_VISUAL,))
        else:
            conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (ACTIVE_VISUAL, dumps({"model": target.model, "digest": target.digest})))
        self._prune(conn, target, before)

    @staticmethod
    def _prune(conn: Any, current: Target | None, before: Any) -> None:
        """Keep picture spaces of the new and the previous model (so going back is immediate) and drop
        older ones. Caption spaces follow the passage models in use now or just before."""
        keep = {(current.model, current.digest)} if current else set()
        if isinstance(before, dict):
            keep.add((before.get("model"), before.get("digest")))
        if not keep:
            return
        for row in conn.execute("SELECT key, model, digest FROM embedding_spaces WHERE modality = 'image'").fetchall():
            if (row["model"], row["digest"]) not in keep:
                conn.execute("DELETE FROM embedding_spaces WHERE key = ?", (row["key"],))

    def advance(self, models: list[ModelInfo], target: Target | None, *, text_switch_pending: bool) -> bool:
        """Activate or retire the picture index when nothing else has to change with it."""
        choice = self.choice(models)
        active = self.stored_active()
        if choice.problem is not None:
            return False
        if choice.model is None:
            if active is not None and not text_switch_pending:
                with self._db.transaction() as conn:
                    self.write_active(conn, None)
                return True
            return False
        if target is None or target == active:
            return False
        # A configuration that also changes the passage model switches with it (see the indexer). Otherwise
        # a first index has nothing to protect, and a replacement waits until it is complete.
        if text_switch_pending or (active is not None and not self.ready_to_activate(target)):
            return False
        with self._db.transaction() as conn:
            self.write_active(conn, target)
        return True

    # -- what the interface shows --------------------------------------------------
    def status(self, models: list[ModelInfo]) -> dict[str, Any]:
        choice = self.choice(models)
        active = self.stored_active()
        usable = self.usable()
        with self._db.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (ACTIVE_MODEL,)).fetchone()
            total = conn.execute("SELECT COUNT(*) FROM document_figures f JOIN documents d ON d.id = f.document_id "
                                 "WHERE d.status = 'ready'").fetchone()[0]
        text_model = loads(row["value"], None) if row else None
        building: Target | None = None
        if choice.model is not None:
            try:
                building = Target(choice.model, self._backend.embedding_digest(choice.model))
            except OllamaError:
                building = None
        shown = building or active
        pending_documents = len(self.pending(shown)) if shown else 0
        missing = sum(self._missing_counts(shown).values()) if shown else 0
        failed = 0
        if shown:
            with self._db.connect() as conn:
                failed = conn.execute("SELECT COUNT(*) FROM figure_vectors WHERE error_code IS NOT NULL AND space_key LIKE ?",
                                      (build_key(shown.model, shown.digest, IMAGE_RECIPE) + ":%",)).fetchone()[0]
        problem = PROBLEMS.get(choice.problem or "") or (self._failure[1] if self._failure and choice.model else None)
        return {
            "mode": choice.mode,
            "chosen": self._settings.get().retrieval_mode,
            "visual_model": choice.model,
            "active_text_model": text_model,
            "active_visual_model": active.model if active else None,
            "pixel_search": usable is not None,
            "unasked_pictures": self.calibration(usable) is not None,
            "switching": bool(building and active and building != active),
            "figures": {"total": total, "indexed": max(0, total - missing - failed), "failed": failed,
                        "documents_pending": pending_documents},
            "problem": problem,
        }
