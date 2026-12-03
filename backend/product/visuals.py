"""Pictures in PDFs: the regions on a page, one region as an image, and which local model can see.

All PDF reading happens in the sandboxed worker (:mod:`visual_worker`), on demand
and one region at a time. Nothing rendered is written to disk; a small in-memory
cache keeps recently shown crops from starting a new worker each time.

A model listing "vision" among its capabilities is not enough: with Ollama
0.40.16 on the development laptop, ``gemma4:e2b`` lists it, names a solid
colour, and cannot read large printed text, so it answers about pictures it has
not seen. Before a model is given a figure for the first time, it is asked to
read a small built-in image; the result is remembered for that model.
"""

from __future__ import annotations

import base64
from collections import OrderedDict
import math
import threading
from typing import Any

from .config import AppConfig
from .db import Database, dumps, loads
from .library import Library, LibraryError
from .ollama import ModelInfo
from .sandbox import SandboxError, run_worker


MIN_SIDE_POINTS = 6.0
DEFAULT_SIDE = 1024
# Long side, in pixels, of the image given to a vision model (measured with lfm3-vl:latest: 768 and
# 1024 read synthetic charts equally well; 1280 was slower and misread a table once).
MODEL_SIDE = 896
MAX_SIDE = 1600
_CACHE_BYTES = 24 * 1024 * 1024
_TIMEOUT = 45.0
_MEMORY = 1024 * 1024 * 1024
_MESSAGES = {
    "region_outside_page": "That area is outside the page.",
    "page_not_found": "This page does not exist.",
    "sandbox_unavailable": "The PDF reader could not start with its required protections.",
    "extraction_timeout": "Reading this part of the page took too long.",
    "pdf_too_complex": "This page needs more memory than allowed to render safely.",
}


def clean_region(value: object) -> list[float]:
    """One finite, non-empty rectangle in PDF user space."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise LibraryError("region_invalid", 400, "Select an area of the page.")
    numbers = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item) or abs(item) > 1e5:
            raise LibraryError("region_invalid", 400, "Select an area of the page.")
        numbers.append(round(float(item), 2))
    x0, y0, x1, y1 = numbers
    left, right, bottom, top = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    if right - left < MIN_SIDE_POINTS or top - bottom < MIN_SIDE_POINTS:
        raise LibraryError("region_invalid", 400, "Select a larger area.")
    return [left, bottom, right, top]


MAX_SHAPE_POINTS = 96


def clean_shape(value: object) -> list[list[float]] | None:
    """A freeform outline: 3 to 96 finite points in PDF user space, or None when there is none."""
    if value is None or value == []:
        return None
    if not isinstance(value, (list, tuple)) or not 3 <= len(value) <= MAX_SHAPE_POINTS:
        raise LibraryError("region_invalid", 400, f"An outline has 3 to {MAX_SHAPE_POINTS} points.")
    points = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) != 2 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 1e5 for v in point):
            raise LibraryError("region_invalid", 400, "Select an area of the page.")
        points.append([round(float(point[0]), 2), round(float(point[1]), 2)])
    return points


def shape_bounds(points: list[list[float]]) -> list[float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


class Visuals:
    def __init__(self, library: Library, config: AppConfig) -> None:
        self._library = library
        self._config = config
        self._slots = threading.Semaphore(2)
        self._cache: OrderedDict[tuple, tuple[int, dict[str, Any]]] = OrderedDict()
        self._cached_bytes = 0
        self._lock = threading.Lock()

    def _run(self, document_id: str, page: int, request: dict[str, Any], key: tuple, timeout: float = _TIMEOUT) -> dict[str, Any]:
        document = self._library.get(document_id)  # 404 for unknown or removed documents
        if not isinstance(page, int) or isinstance(page, bool) or page < 1 or (document["page_count"] and page > document["page_count"]):
            raise LibraryError("page_not_found", 404, _MESSAGES["page_not_found"])
        path = self._library.file_path(document_id)
        key = (path.name, page, *key)  # the file name is the content hash
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit[1]
        if not self._slots.acquire(timeout=_TIMEOUT):
            raise LibraryError("busy", 503, "Still reading other parts of the document. Try again shortly.")
        try:
            result = run_worker({**request, "path": str(path), "page": page, "max_pages": self._config.max_pages},
                                temp_dir=self._config.temp_dir / "visual", timeout=timeout,
                                memory_limit=min(_MEMORY, self._config.extraction_memory_bytes))
        except SandboxError as exc:
            raise LibraryError(exc.code, 502, _MESSAGES.get(exc.code, "This part of the page could not be read.")) from exc
        finally:
            self._slots.release()
        if not result.get("ok"):
            code = str(result.get("error") or "extraction_failed")
            raise LibraryError(code, 400 if code == "region_outside_page" else 404 if code == "page_not_found" else 502,
                               _MESSAGES.get(code, "This part of the page could not be read."))
        size = sum(len(str(value)) for value in result.values())
        with self._lock:
            if size <= _CACHE_BYTES and key not in self._cache:
                self._cache[key] = (size, result)
                self._cached_bytes += size
                while self._cached_bytes > _CACHE_BYTES:
                    _key, (dropped, _value) = self._cache.popitem(last=False)
                    self._cached_bytes -= dropped
        return result

    def regions(self, document_id: str, page: int) -> list[dict[str, Any]]:
        """The pictures found on a page: placed images and clusters of vector drawing."""
        return self._run(document_id, page, {"mode": "regions"}, ("regions",))["regions"]

    def scan(self, document_id: str) -> dict[str, Any]:
        """Every picture in the document with its caption and surroundings (one pass, nothing rendered)."""
        return self._run(document_id, 1, {"mode": "figures"}, ("figures",), timeout=150)

    def crops(self, document_id: str, regions: list[dict[str, Any]], long_side: int,
              cancel: threading.Event | None = None) -> list[str | None]:
        """Base64 PNGs of up to 16 regions, rendered by one contained worker. Not cached: each region is
        embedded once. Nothing is written to disk."""
        path = self._library.file_path(document_id)  # 404 for unknown or removed documents
        request = {"mode": "crops", "path": str(path), "page": 1, "max_pages": self._config.max_pages, "long_side": long_side,
                   "regions": [{"page": r["page"], "rect": r["rect"], "shape": r.get("shape")} for r in regions]}
        if not self._slots.acquire(timeout=_TIMEOUT):
            raise LibraryError("busy", 503, "Still reading other parts of the document. Try again shortly.")
        try:
            result = run_worker(request, temp_dir=self._config.temp_dir / "visual", timeout=_TIMEOUT * 2,
                                memory_limit=min(_MEMORY, self._config.extraction_memory_bytes), cancel=cancel)
        except SandboxError as exc:
            raise LibraryError(exc.code, 502, _MESSAGES.get(exc.code, "These parts of the document could not be read.")) from exc
        finally:
            self._slots.release()
        images = result.get("images") if result.get("ok") else None
        if not isinstance(images, list) or len(images) != len(regions):
            raise LibraryError("extraction_failed", 502, "These parts of the document could not be read.")
        return images

    def metadata(self, document_id: str) -> dict[str, Any]:
        """Details recorded in the PDF file (its author)."""
        return self._run(document_id, 1, {"mode": "metadata"}, ("metadata",))

    def region(self, document_id: str, page: int, rect: object, long_side: int = DEFAULT_SIDE,
               thumbnail: bool = False, shape: object = None) -> dict[str, Any]:
        """One region as PNG (base64) with its native text, caption and the page text around it.

        With an outline (``shape``), the region is the outline's bounding box and everything outside
        the outline is white.
        """
        outline = clean_shape(shape)
        values = clean_region(shape_bounds(outline) if outline else rect)
        side = max(192, min(MAX_SIDE, int(long_side)))
        request = {"mode": "region", "rect": values, "long_side": side, "thumbnail": thumbnail}
        if outline:
            request["shape"] = outline
        view = self._run(document_id, page, request,
                         ("region", *values, side, thumbnail, *(v for point in outline or [] for v in point)))
        return {**view, "shape": outline}

    def png(self, document_id: str, page: int, rect: object, long_side: int = DEFAULT_SIDE, shape: object = None) -> bytes:
        data = base64.b64decode(self.region(document_id, page, rect, long_side, shape=shape)["image"])
        if not data.startswith(b"\x89PNG"):
            raise LibraryError("extraction_failed", 502)
        return data


# ------------------------------------------------------------------ which model can see

CHECK_PROMPT = "Read the text in this image. Reply with only that text."
CHECK_IMAGE = (
    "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"
)


def passes_check(reply: str) -> bool:
    text = "".join(ch for ch in reply.casefold() if ch.isalnum())
    return "kite47" in text


def vision_candidates(installed: list[ModelInfo], chat_model: str | None, preferred: str | None) -> list[str]:
    """Models to try for a figure, in order: the chosen figure model only; else the chat model, then smaller first."""
    seeing = [m for m in installed if m.can_chat and "vision" in m.capabilities and not m.can_embed]
    names = [m.name for m in seeing]
    if preferred:
        return [preferred] if preferred in names else []
    ordered = sorted(seeing, key=lambda m: (m.name != chat_model, m.parameters or 1e12, m.size_bytes))
    return [m.name for m in ordered]


class VisionChecks:
    """Remembers, per installed model and Ollama version, whether it could read the built-in image.

    Upgrading Ollama (or the model) makes the check run again: what a runtime can do with images can change.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _key(model: ModelInfo, version: str) -> str:
        return f"{model.name}|{model.digest}|{version}"

    def _all(self) -> dict[str, bool]:
        with self._db.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'vision.checks'").fetchone()
        value = loads(row["value"], {}) if row else {}
        return value if isinstance(value, dict) else {}

    def known(self, model: ModelInfo, version: str) -> bool | None:
        if model.digest is None:
            return None
        value = self._all().get(self._key(model, version))
        return value if isinstance(value, bool) else None

    def record(self, model: ModelInfo, version: str, passed: bool) -> None:
        if model.digest is None:
            return
        with self._db.transaction() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'vision.checks'").fetchone()
            value = loads(row["value"], {}) if row else {}
            value = dict(list((value if isinstance(value, dict) else {}).items())[-40:])
            value[self._key(model, version)] = bool(passed)
            conn.execute("INSERT INTO settings(key, value) VALUES ('vision.checks', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (dumps(value),))

    def forget(self) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM settings WHERE key = 'vision.checks'")
