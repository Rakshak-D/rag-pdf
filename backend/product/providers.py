"""Embedding providers: what each model can encode, and proof that it really can.

Every vector the product stores or compares comes through :class:`EmbeddingBackend`, which routes
a model reference to the service that runs it: Ollama, or the optional research worker
(``research:`` references, see :mod:`research_embeddings`). Both offer the same four operations:
list models, report a model's immutable digest, embed text and embed images.

Advertising "embedding" and "vision" is not proof that a model places pictures and words in one
space, and neither are vectors of equal size. Before a model is used for picture search it must find
each of four drawn test pictures from its description, each description from its picture, and
each picture again from a shifted copy (:class:`SharedSpaceChecks`).

Raw similarity scores mean something only for the exact model they were measured on, so the
thresholds that decide whether an unrequested picture is worth showing are tied to a digest
(:data:`CALIBRATIONS`). A model without them is still used to rank pictures the user asks for.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass
import struct
import time
from typing import Any
import zlib

import numpy as np

from .db import Database, dumps, loads
from .ollama import ModelInfo, OllamaClient, OllamaError, embedding_prefixes


RESEARCH_PREFIX = "research:"


def is_research(model: str | None) -> bool:
    return bool(model) and str(model).startswith(RESEARCH_PREFIX)


def embeds_text(model: ModelInfo) -> bool:
    """Can index passages."""
    return model.can_embed


def embeds_images(model: ModelInfo) -> bool:
    """Claims to embed pictures and to match them with text queries (still to be qualified)."""
    return "image-embedding" in model.capabilities or (model.can_embed and "vision" in model.capabilities)


def is_multimodal(model: ModelInfo) -> bool:
    """One model for both passages and pictures."""
    return embeds_text(model) and embeds_images(model)


class EmbeddingBackend:
    """Routes embedding requests to Ollama or the optional research worker."""

    #: How old a digest may be when it only names the space to look in. What vectors are accepted or
    #: compared is always confirmed with :meth:`current_digest` (Ollama takes ~140 ms to list its models).
    DIGEST_SECONDS = 2.0

    def __init__(self, ollama: OllamaClient, research: Any | None = None) -> None:
        self.ollama = ollama
        self.research = research
        self.semantic = None
        self._digests: dict[str, tuple[float, str]] = {}

    def version(self) -> str:
        return self.ollama.version()

    def list_models(self, *, fresh: bool = False) -> list[ModelInfo]:
        extra = self.semantic.models() if self.semantic else []
        if self.semantic:
            settings = self.semantic.settings.get()
            if settings.retrieval_mode == "text" and (settings.embedding_model or "").startswith(("cloud:", "onnx:")):
                with self.semantic.db.connect() as conn:
                    row = conn.execute("SELECT value FROM settings WHERE key='index.active_model'").fetchone()
                active = loads(row[0], None) if row else None
                if not active or active.startswith(("cloud:", "onnx:")):
                    return extra
        try:
            models = self.ollama.list_models(fresh=fresh)
        except OllamaError:
            if not extra:
                raise
            models = []
        if self.research is not None:
            # Listed after Ollama's, and never chosen automatically (see settings.pick_embedding_model).
            models = models + self.research.list_models()
        return models + extra

    def _service(self, model: str) -> Any:
        if self.semantic and model.startswith(("onnx:", "cloud:")):
            return self.semantic
        if is_research(model):
            if self.research is None:
                raise OllamaError("embedding_model_unavailable", "The research embedding models are not available here.")
            return self.research
        return self.ollama

    def current_digest(self, model: str) -> str:
        """The model's digest, asked now."""
        try:
            digest = self._service(model).embedding_digest(model)
        except OllamaError:
            self._digests.pop(model, None)
            raise
        self._digests[model] = (time.monotonic(), digest)
        return digest

    def embedding_digest(self, model: str) -> str:
        """The model's digest, at most :data:`DIGEST_SECONDS` old."""
        held = self._digests.get(model)
        if held is not None and time.monotonic() - held[0] < self.DIGEST_SECONDS:
            return held[1]
        return self.current_digest(model)

    def forget_digests(self) -> None:
        self._digests.clear()

    def embed(self, model: str, inputs: list[str], *, keep_alive: str = "2m") -> list[list[float]]:
        return self._service(model).embed(model, inputs, keep_alive=keep_alive)

    def embed_images(self, model: str, images: list[str], *, keep_alive: str = "2m") -> list[list[float]]:
        """``images`` are base64 PNG or JPEG files. No task prompt applies to a picture."""
        return self._service(model).embed_images(model, images, keep_alive=keep_alive)


def unit_rows(values: Any, count: int) -> np.ndarray:
    """A validated, normalized float32 matrix with one row per input."""
    try:
        matrix = np.asarray(values, dtype=np.float32)
    except (TypeError, ValueError, OverflowError) as exc:
        raise OllamaError("invalid_embeddings", "The embedding model returned inconsistent vectors.") from exc
    if matrix.ndim != 2 or len(matrix) != count or not matrix.shape[1]:
        raise OllamaError("invalid_embeddings", "The embedding model returned inconsistent vectors.")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(norms).all():
        raise OllamaError("invalid_embeddings", "The embedding model returned nonfinite vectors.")
    return matrix / np.where(norms > 0, norms, 1)


# ------------------------------------------------------------------ thresholds

@dataclass(frozen=True)
class Calibration:
    """Raw cosine thresholds between a question and a picture, measured for one model.

    ``strong``: shown unasked on this alone. ``support``: shown unasked only with agreement from
    the text (see :func:`figures.select`). ``floor``: the least a requested picture must reach.
    ``similar``: the least another picture must reach to count as similar-looking.
    """

    strong: float
    support: float
    floor: float
    similar: float


# Measured on the frozen corpus in docs/product/MULTIMODAL-REPORT.md (development split only).
CALIBRATIONS: dict[str, Calibration] = {
    # embeddinggemma-2:740m
    "f4981a15b99858ad1f2e0729416e526be7b4f428291b40082b9e4f7b27b5f62f": Calibration(0.75, 0.66, 0.66, 0.86),
}
# The research OpenCLIP weights are identified by their download snapshot; see research_embeddings.
RESEARCH_CALIBRATIONS: dict[str, Calibration] = {
    "research:openclip-vit-l-14": Calibration(0.31, 0.275, 0.25, 0.80),
}


def calibration_for(model: str, digest: str) -> Calibration | None:
    return RESEARCH_CALIBRATIONS.get(model) if is_research(model) else CALIBRATIONS.get(digest)


# ------------------------------------------------------------------ shared-space qualification

CHECK_VERSION = 1
_CHECK_TEXTS = ("a red circle", "blue horizontal stripes", "a green triangle", "a black and white checkerboard")


def _png(pixels: np.ndarray) -> str:
    height, width, _ = pixels.shape
    raw = b"".join(b"\x00" + pixels[y].tobytes() for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    return base64.b64encode(data).decode("ascii")


def check_images(shift: int = 0) -> list[str]:
    """The four drawn test pictures, in the order of ``_CHECK_TEXTS``; ``shift`` moves the drawing."""
    side = 224
    y, x = np.mgrid[0:side, 0:side]
    x, y = x - shift, y - shift

    def canvas(mask: np.ndarray, colour: tuple[int, int, int]) -> np.ndarray:
        out = np.full((side, side, 3), 255, dtype=np.uint8)
        out[mask] = colour
        return out

    circle = canvas((x - 112) ** 2 + (y - 112) ** 2 <= 76 ** 2, (214, 30, 30))
    stripes = canvas((y // 28) % 2 == 0, (28, 70, 200))
    triangle = canvas((y >= 40) & (y <= 184) & (np.abs(x - 112) <= (y - 40) * 0.6), (24, 150, 60))
    board = canvas(((x // 28) + (y // 28)) % 2 == 0, (10, 10, 10))
    return [_png(item) for item in (circle, stripes, triangle, board)]


class SharedSpaceChecks:
    """Remembers, per model digest and service version, whether the shared-space test passed."""

    SETTING = "embedding.checks"

    def __init__(self, db: Database, backend: EmbeddingBackend, cancelled: Callable[[], bool]) -> None:
        self._db = db
        self._backend = backend
        self._cancelled = cancelled

    def _check_running(self) -> None:
        if self._cancelled():
            raise OllamaError("cancelled")

    def _key(self, model: str, digest: str) -> str:
        if is_research(model):
            runtime = "research"
        else:
            version = self._backend.version()
            if not version:
                raise OllamaError("ollama_unreachable", "Ollama did not report a runtime version.")
            runtime = f"{self._backend.ollama.base_url}|{version}"
        return f"{CHECK_VERSION}|{model}|{digest}|{runtime}"

    def _all(self) -> dict[str, bool]:
        with self._db.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (self.SETTING,)).fetchone()
        value = loads(row["value"], {}) if row else {}
        return value if isinstance(value, dict) else {}

    def known(self, model: str, digest: str) -> bool | None:
        value = self._all().get(self._key(model, digest))
        return value if isinstance(value, bool) else None

    def qualify(self, model: str, digest: str) -> bool:
        """Run the test once; raises OllamaError if the model cannot be asked at all."""
        self._check_running()
        key = self._key(model, digest)
        known = self._all().get(key)
        if isinstance(known, bool):
            return known
        passed = self._run(model)
        self._check_running()
        if self._backend.current_digest(model) != digest or self._key(model, digest) != key:
            raise OllamaError("embedding_model_changed", "The picture model or runtime changed during qualification.")
        with self._db.transaction() as conn:
            self._check_running()
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (self.SETTING,)).fetchone()
            value = loads(row["value"], {}) if row else {}
            value = dict(list((value if isinstance(value, dict) else {}).items())[-40:])
            value[key] = passed
            conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (self.SETTING, dumps(value)))
        return passed

    def _run(self, model: str) -> bool:
        document_prefix, query_prefix = embedding_prefixes(model)
        count = len(_CHECK_TEXTS)
        try:
            self._check_running()
            pictures = unit_rows(self._backend.embed_images(model, check_images(), keep_alive="2m"), count)
            self._check_running()
            moved = unit_rows(self._backend.embed_images(model, check_images(shift=11), keep_alive="2m"), count)
            self._check_running()
            queries = unit_rows(self._backend.embed(model, [query_prefix + text for text in _CHECK_TEXTS], keep_alive="2m"), count)
        except OllamaError as exc:
            # A model that refuses pictures ("does not support media embeddings") has simply failed.
            if exc.status in {400, 501} or exc.code == "model_cannot_embed":
                return False
            raise
        if pictures.shape[1] != queries.shape[1]:
            return False
        expected = np.arange(count)
        scores = queries @ pictures.T
        return bool((scores.argmax(axis=1) == expected).all() and (scores.argmax(axis=0) == expected).all()
                    and ((moved @ pictures.T).argmax(axis=1) == expected).all())

    def forget(self) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (self.SETTING,))
