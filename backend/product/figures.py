"""Pictures in documents: listing them, embedding them, and finding the ones that answer a question.

**Listing.** One pass of the restricted reader over a document's pages reads where each picture is,
its caption, the words printed in it and the text around it. Nothing is rendered by this pass.

**Embedding.** With a picture model, each listed region is rendered (in the same restricted reader,
sixteen at a time) and its *pixels* are embedded; no picture is kept and no model describes it. Its
caption text is also embedded with the passage model. Both are stored in ``figure_vectors`` under
the space that made them. Without a picture model only the captions are embedded, when a question
first needs them, and pictures are found by their descriptions alone.

**Ranking.** Scores from different spaces are never compared as they are. Each signal is first
standardised over the figures in scope, then combined with weights chosen on the development
queries of the benchmark in docs/product/MULTIMODAL-REPORT.md.

**Selection.** Ranking always has a first place, so ranking alone would always show something.
:func:`select` decides what is worth showing, from raw scores calibrated for the exact model.

Only the few figures chosen for a question are ever shown to a vision model.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import logging
import re
import threading
from typing import Any, Callable

import numpy as np

from .db import Database, dumps, loads, now
from .embedding import (CAPTION_RECIPE, CROP_SIDE, IMAGE_RECIPE, build_key, checked_image_vectors, checked_vectors,
                        register_space)
from .library import LibraryError
from .ollama import OllamaError, embedding_prefixes
from .providers import Calibration, EmbeddingBackend
from .retrieval import _STOPWORDS, Hit
from .visuals import Visuals


log = logging.getLogger("rag_pdf.figures")

#: Raised when the way figures are listed or filtered changes, so documents are scanned again.
VERSION = 4
#: Figures given to an answer, how many of those a vision model examines, and how many may be added
#: to an answer whose question did not ask for pictures.
SHOWN = 4
EXAMINED = 3
UNASKED = 2
MIN_UNCAPTIONED_AREA = 0.03
MIN_DIAGRAM_AREA = 0.05
MIN_DIAGRAM_STROKES = 5
MAX_PICTURE_TEXT = 0.5     # an "image" mostly covered by the page's own text is a shaded text box
MAX_DIAGRAM_TEXT = 0.45
MAX_UNCAPTIONED_ASPECT = 7.0
MAX_DIAGRAM_ASPECT = 12.0  # a left-to-right pipeline is wide; a rule or banner is wider still
# A picture this large that merely shares its place with others (a report's figure slot) is not furniture.
MAX_FURNITURE_AREA = 0.1
RENDER_BATCH = 8

# Fusion (visual search): standardised picture score + CAPTION_WEIGHT x standardised caption score
# + WORD_WEIGHT x share of the question's words found in the caption. See "Fusion" in the report.
CAPTION_WEIGHT = 0.3
WORD_WEIGHT = 1.0
#: Chosen figures stay within this much of the best chosen one.
TAIL = 2.5

_ASKS = re.compile(
    r"(?i)\b(?:images?|pictures?|photos?|photographs?|figures?(?!\s+out\b)|fig\.|diagrams?|charts?|graphs?|illustrations?|visuals?|visually|"
    r"plots?|schematics?|drawings?|screenshots?|infographics?|looks?\s+like|table\s+\d+|depict(?:s|ed|ing)?|shown\s+in)\b"
    r"|\bshow\s+(?:me\b|and\s+explain\b)")
_DECLINES = re.compile(r"(?i)\b(?:without|no|don'?t\s+(?:show|include|use)|do\s+not\s+(?:show|include|use)|text\s+only)\s+(?:any\s+|the\s+)?"
                       r"(?:images?|pictures?|photos?|figures?|diagrams?|charts?|visuals?)\b")
# Questions after one fact. A picture rarely improves such an answer, so none is added unasked.
_LOOKUP = re.compile(
    r"(?i)^\W*(?:who|whom|whose|when)\b|^\W*how\s+(?:much|many|long|old|far|fast|big|heavy|tall|high)\b"
    r"|^\W*(?:what|which)\s+(?:year|date|day|month|organi[sz]ation|company|agency|language|person|author)\b"
    r"|^\W*what\s+(?:is|was|are|were)\s+the\s+(?:mass|weight|cost|price|budget|date|name|number)\b")
# Words that say pictures are wanted, not what they should be of.
_INTENT_WORDS = re.compile(r"(?i)\b(?:with|show|me|and|explain|using|include|the|from|document|documents|pdf|images?|pictures?|photos?|"
                           r"photographs?|figures?|illustrations?|visuals?|visually)\b")
_SIMILAR = re.compile(r"(?i)\b(?:similar|related|comparable|resembl\w+|looks?\s+like\s+this)\b.*\b(?:images?|pictures?|photos?|figures?|diagrams?|charts?|ones?)\b"
                      r"|\b(?:images?|pictures?|photos?|figures?|diagrams?|charts?)\b.*\b(?:similar|like\s+this|resembl\w+)\b"
                      r"|\bfind\s+(?:me\s+)?(?:anything\s+|something\s+)?(?:similar|more\s+like\s+this)\b")
# Words naming a kind of picture rather than its subject.
_KIND_WORDS = frozenset("""image images picture pictures photo photos photograph photographs figure figures diagram diagrams chart charts
graph graphs illustration illustrations visual visuals visually plot plots schematic drawing drawings screenshot table look looks like
shown depicts depicted find supporting evidence demonstrates these those this that two three four five both each all
any some another other explain describe show see using use please paper report document documents pdf result finding visual""".split())
_NUMBERED = re.compile(r"(?i)\b(figure|fig\.?|table|chart|diagram|plate|scheme)\s*\.?\s*(\d+)")
_WORD = re.compile(r"\w+", re.UNICODE)
_SEVERAL = re.compile(r"(?i)\b(?:images|pictures|photos|photographs|figures|diagrams|charts|graphs|illustrations|visuals)\b")


def wants_several(question: str) -> bool:
    """Asked for pictures in the plural: all that were chosen are shown, not only those cited."""
    return bool(_SEVERAL.search(question))


def wants_figures(question: str) -> bool:
    """Whether the question asks about pictures: they are then looked at and cited, or their absence
    is said. Other questions may still get related pictures (:func:`select`)."""
    return bool(_ASKS.search(question)) and not _DECLINES.search(question)


def wants_overview(question: str) -> bool:
    """A request for representative figures across the document, with no named subject."""
    if not wants_figures(question) or _NUMBERED.search(question) or wants_similar(question):
        return False
    visual = r"(?:images|pictures|photos|photographs|figures|diagrams|charts|graphs|illustrations|visuals)"
    if re.search(rf"\b{visual}\s+(?:of|about|showing|depicting|related to)\b", question, re.IGNORECASE):
        return False
    important = re.search(rf"\b(?:important|key|main|notable|representative|significant|all)\s+{visual}\b", question, re.IGNORECASE)
    whole = re.search(r"\b(?:whole|complete|entire|full)\s+(?:pdf|document|report|paper)\b", question, re.IGNORECASE)
    return bool(important or (whole and re.search(r"\b(?:find|show|list|identify|pick)\b", question, re.IGNORECASE)))


def wants_subject_gallery(question: str) -> bool:
    """A direct request to display pictures of a subject, without an explanation."""
    return (wants_figures(question) and not _NUMBERED.search(question) and not wants_similar(question)
            and bool(re.match(r"\s*(?:please\s+)?(?:give|show|find|list|display|get)\b", question, re.IGNORECASE))
            and any(re.match(r"\s+(?:of|showing|depicting)\s+\w", question[match.end():], re.IGNORECASE)
                    for match in _SEVERAL.finditer(question))
            and not re.search(r"\b(?:explain|describe|compare|contrast|why|how|each|both)\b", question, re.IGNORECASE))


def region_captions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Separate explicitly labelled halves only when the two crops match that layout."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    result = [dict(row) for row in rows]
    for item in result:
        if item["caption"]:
            groups.setdefault((item["document_id"], item["page"], item["caption"]), []).append(item)
    for (_, _, caption), items in groups.items():
        if len(items) < 2:
            continue
        for item in items:
            item["shared_caption"] = caption
        pieces = re.split(r"\(\s*(left|right|top|bottom)\s*\)", caption, flags=re.IGNORECASE)
        if len(items) != 2 or len(pieces) != 5:
            continue
        labels = (pieces[1].lower(), pieces[3].lower())
        if set(labels) not in ({"left", "right"}, {"top", "bottom"}):
            continue
        axis = 0 if "left" in labels else 1
        first, second = sorted(items, key=lambda item: item["rect"][axis])
        if first["rect"][axis + 2] > second["rect"][axis]:
            continue
        across = 1 - axis
        if min(first["rect"][across + 2], second["rect"][across + 2]) <= max(first["rect"][across], second["rect"][across]):
            continue
        first_label = "left" if axis == 0 else "top"
        for item, label in ((first, first_label), (second, "right" if axis == 0 else "bottom")):
            part = pieces[0] if labels[0] == label else pieces[2]
            if labels[1] == label and part.lstrip().startswith(","):
                part = re.split(r"(?<=[.!?])\s+(?=[A-Z])", part)[-1]
            part = re.sub(r"^\s*(?:(?:figure|fig\.?|plate)\s*\d+\s*[:.]\s*|[,;:–—-]\s*|and\s+)+", "", part, flags=re.IGNORECASE)
            part = part.strip(" .,;:")
            if part:
                item["caption"] = item["text"] = part[0].upper() + part[1:]
                item["caption_scoped"] = True
    return result


def overview(rows: list[dict[str, Any]], documents: list[dict[str, Any]], limit: int = SHOWN) -> list[dict[str, Any]]:
    """Rank captioned, substantial figures by theme coverage and spread them across pages."""
    def terms(value: str) -> set[str]:
        return {word for word in _WORD.findall(value.casefold()) if len(word) > 3 and word not in _STOPWORDS}

    ranked = []
    for document in documents:
        items = [item for item in rows if item["document_id"] == document["id"]]
        topics = terms(document["title"])
        pages: dict[int, set[str]] = {}
        for item in items:
            pages.setdefault(item["page"], set()).update(terms(item["caption"]))
        frequency = Counter(term for page_terms in pages.values() for term in page_terms)
        for item in items:
            matched = terms(item["caption"] or item["text"][:320])
            recurring = sum(frequency[term] > 1 for term in matched)
            score = bool(item["caption"]) + min(item["area"], .35) + .12 * min(recurring, 4) + .1 * min(len(matched & topics), 3)
            ranked.append({**item, "score": score})
    ranked.sort(key=lambda item: -item["score"])
    pages = set()
    distinct = []
    for item in ranked:
        key = (item["document_id"], item["page"])
        if key not in pages:
            distinct.append(item)
            pages.add(key)
    return _per_document_first(distinct, limit)


def declines_figures(question: str) -> bool:
    return bool(_DECLINES.search(question))


def wants_similar(question: str) -> bool:
    """Asked, about a selected picture, for other pictures like it."""
    return bool(_SIMILAR.search(question)) and not _DECLINES.search(question)


def is_lookup(question: str) -> bool:
    return bool(_LOOKUP.search(question))


def _keep(figure: dict[str, Any]) -> bool:
    """Logos, rules, banners, shaded text boxes and decoration are left out; real pictures and
    anything captioned stay."""
    text_share = figure.get("text_share", 0.0)
    if figure["kind"] == "image" and text_share >= MAX_PICTURE_TEXT:
        return False
    if figure["caption"]:
        return True
    if figure.get("aspect", 1.0) > (MAX_DIAGRAM_ASPECT if figure["kind"] == "drawing" else MAX_UNCAPTIONED_ASPECT):
        return False
    if figure["kind"] == "page":
        return True
    if figure["kind"] == "image":
        return figure["area"] >= MIN_UNCAPTIONED_AREA
    return (figure["area"] >= MIN_DIAGRAM_AREA and figure.get("strokes", 0) >= MIN_DIAGRAM_STROKES
            and text_share <= MAX_DIAGRAM_TEXT)


def _without_repeats(figures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Page furniture is what keeps returning to one place on three or more pages. The exception is a
    picture of real size whose content shows it is a different one each time (charts laid out alike).
    Whole scanned pages are kept too."""
    place = lambda figure: tuple(round(v / 6) for v in figure["rect"])  # noqa: E731
    places: dict[tuple, set[int]] = {}
    pictures: dict[tuple, set[int]] = {}
    for figure in figures:
        places.setdefault(place(figure), set()).add(figure["page"])
        if figure.get("content"):
            pictures.setdefault((place(figure), figure["content"]), set()).add(figure["page"])

    def furniture(figure: dict[str, Any]) -> bool:
        if len(places[place(figure)]) < 3:
            return False
        # A drawing has no content identity, so nothing shows that it differs from page to page.
        different = bool(figure.get("content")) and len(pictures[(place(figure), figure["content"])]) < 3
        return not (different and figure["area"] >= MAX_FURNITURE_AREA)

    return [f for f in figures if f["caption"] or f["kind"] == "page" or not furniture(f)]


def description(figure: dict[str, Any]) -> str:
    parts = [figure["caption"], figure.get("inside", ""), figure["context"][:320]]
    return " ".join(part for part in parts if part)[:900] or f"Picture on page {figure['page']}"


def region_key(document_id: str, page: int, rect: list[float], shape: Any = None) -> str:
    """A figure's identity: the same region of the same file keeps its vectors across rescans."""
    place = (document_id, page, [round(float(v)) for v in rect], [[round(float(v)) for v in p] for p in shape or []])
    return hashlib.sha256(repr(place).encode()).hexdigest()[:32]


def _text_key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:32]


class FigureIndex:
    def __init__(self, db: Database, backend: EmbeddingBackend, visuals: Visuals) -> None:
        self._db = db
        self._backend = backend
        self._visuals = visuals
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # -- listing -----------------------------------------------------------
    def listed(self, document_id: str) -> bool:
        with self._db.connect() as conn:
            scan = conn.execute("SELECT version FROM figure_scans WHERE document_id = ?", (document_id,)).fetchone()
        return scan is not None and scan["version"] == VERSION

    def ensure(self, document_id: str) -> int:
        """List the document's figures once; returns how many there are."""
        with self._guard:
            lock = self._locks.setdefault(document_id, threading.Lock())
        with lock:
            if self.listed(document_id):
                with self._db.connect() as conn:
                    return conn.execute("SELECT COUNT(*) FROM document_figures WHERE document_id = ?", (document_id,)).fetchone()[0]
            result = self._visuals.scan(document_id)
            kept = _without_repeats([figure for figure in result["figures"] if _keep(figure)])
            with self._db.transaction() as conn:
                if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                    return 0
                conn.execute("DELETE FROM document_figures WHERE document_id = ?", (document_id,))
                keys = []
                for ordinal, figure in enumerate(kept):
                    key = region_key(document_id, figure["page"], figure["rect"], figure.get("shape"))
                    keys.append(key)
                    conn.execute(
                        "INSERT INTO document_figures(document_id, ordinal, page, kind, rect, shape, caption, context, area, region_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (document_id, ordinal, figure["page"], figure["kind"], dumps(figure["rect"]),
                         dumps(figure["shape"]) if figure.get("shape") else None, figure["caption"],
                         description(figure), figure["area"], key))
                # Vectors of regions that are no longer listed are obsolete; unchanged regions keep theirs.
                placeholders = ",".join("?" for _ in keys) or "''"
                conn.execute(f"DELETE FROM figure_vectors WHERE document_id = ? AND region_key NOT IN ({placeholders})",
                             (document_id, *keys))
                conn.execute("INSERT INTO figure_scans(document_id, version, pages_scanned, page_count, scanned_at) VALUES (?, ?, ?, ?, ?) "
                             "ON CONFLICT(document_id) DO UPDATE SET version = excluded.version, pages_scanned = excluded.pages_scanned, "
                             "page_count = excluded.page_count, scanned_at = excluded.scanned_at",
                             (document_id, VERSION, result["pages_scanned"], result["page_count"], now()))
            return len(kept)

    def coverage(self, document_id: str) -> tuple[int, int]:
        """(pages scanned, pages in the document)."""
        with self._db.connect() as conn:
            row = conn.execute("SELECT pages_scanned, page_count FROM figure_scans WHERE document_id = ?", (document_id,)).fetchone()
        return (row["pages_scanned"], row["page_count"]) if row else (0, 0)

    def rows(self, document_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM document_figures WHERE document_id = ? ORDER BY ordinal", (document_id,)).fetchall()
        return [{"document_id": document_id, "ordinal": row["ordinal"], "page": row["page"], "kind": row["kind"],
                 "rect": loads(row["rect"], []), "shape": loads(row["shape"], None) if row["shape"] else None,
                 "caption": row["caption"], "text": row["context"], "area": row["area"], "region_key": row["region_key"]}
                for row in rows]

    def selected_caption(self, document_id: str, page: int, view: dict[str, Any]) -> str:
        """Use a panel caption only when the selection matches that indexed region."""
        caption = view["caption"]
        rows = [row for row in self.rows(document_id) if row["page"] == page and row["caption"] == caption]
        if len(rows) < 2:
            return caption
        if not view.get("shape"):
            for item in region_captions(rows):
                if item.get("caption_scoped") and item["rect"] == view["rect"]:
                    return item["caption"]
        return ""

    # -- vectors -----------------------------------------------------------
    def _stored(self, document_id: str, space: str) -> dict[str, Any]:
        with self._db.connect() as conn:
            return {row["region_key"]: row for row in conn.execute(
                "SELECT region_key, content_key, embedding, error_code FROM figure_vectors WHERE document_id = ? AND space_key = ?",
                (document_id, space))}

    def _store(self, document_id: str, space: str, modality: str, model: str, digest: str, recipe: str,
               entries: list[tuple[dict[str, Any], str, bytes | None, str | None]]) -> bool:
        with self._db.transaction() as conn:
            if conn.execute("SELECT 1 FROM documents WHERE id = ? AND status = 'ready'", (document_id,)).fetchone() is None:
                return False  # removed while its pictures were being read: nothing of it is kept
            register_space(conn, space, modality, model, digest, recipe)
            conn.executemany(
                "INSERT OR REPLACE INTO figure_vectors(space_key, document_id, region_key, content_key, page, rect, embedding, "
                "error_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(space, document_id, row["region_key"], content, row["page"], dumps(row["rect"]), blob, error, now())
                 for row, content, blob, error in entries])
            if modality == "caption":
                # Caption vectors are a disposable cache. Keep the space just used and
                # one recent alternative, including when text-only profiles are switched.
                conn.execute("DELETE FROM embedding_spaces WHERE modality='caption' AND key != ? AND key NOT IN ("
                             "SELECT key FROM embedding_spaces WHERE modality='caption' AND key != ? "
                             "ORDER BY created_at DESC, key DESC LIMIT 1)", (space, space))
        return True

    def caption_vectors(self, document_id: str, rows: list[dict[str, Any]], model: str, digest: str,
                        dimension: int) -> dict[str, np.ndarray]:
        """Each figure's description in the passage model's space, embedding what is missing or changed."""
        space = f"{build_key(model, digest, CAPTION_RECIPE)}:{dimension}"
        stored = self._stored(document_id, space)
        vectors: dict[str, np.ndarray] = {}
        missing = []
        for row in rows:
            held = stored.get(row["region_key"])
            if held is not None and held["content_key"] == _text_key(row["text"]) and len(held["embedding"] or b"") == dimension * 4:
                vectors[row["region_key"]] = np.frombuffer(held["embedding"], dtype=np.float32)
            else:
                missing.append(row)
        document_prefix, _ = embedding_prefixes(model)
        for start in range(0, len(missing), 32):
            batch = missing[start:start + 32]
            matrix = checked_vectors(self._backend, model, digest, [document_prefix + row["text"] for row in batch], keep_alive="5m")
            if matrix.shape[1] != dimension:
                raise OllamaError("invalid_embeddings", "The figure embedding dimensions changed.")
            self._store(document_id, space, "caption", model, digest, CAPTION_RECIPE,
                        [(row, _text_key(row["text"]), vector.tobytes(), None) for row, vector in zip(batch, matrix)])
            vectors.update({row["region_key"]: vector for row, vector in zip(batch, matrix)})
        return vectors

    def image_space(self, document_id: str, model: str, digest: str) -> str | None:
        """The picture space of this exact model that holds vectors for the document, if any."""
        prefix = build_key(model, digest, IMAGE_RECIPE) + ":%"
        with self._db.connect() as conn:
            row = conn.execute("SELECT space_key FROM figure_vectors WHERE document_id = ? AND space_key LIKE ? LIMIT 1",
                               (document_id, prefix)).fetchone()
        return row["space_key"] if row else None

    def missing_images(self, document_id: str, model: str, digest: str) -> list[dict[str, Any]]:
        """Listed figures not yet embedded (or recorded as unreadable) by this exact model."""
        prefix = build_key(model, digest, IMAGE_RECIPE) + ":%"
        with self._db.connect() as conn:
            done = {row["region_key"] for row in conn.execute(
                "SELECT region_key FROM figure_vectors WHERE document_id = ? AND space_key LIKE ?", (document_id, prefix))}
        return [row for row in self.rows(document_id) if row["region_key"] not in done]

    def build_images(self, document_id: str, model: str, digest: str, cancel: threading.Event,
                     pause: Callable[[], None] = lambda: None) -> bool:
        """Embed the pictures not yet embedded, a batch at a time; every batch is kept, so an
        interrupted build continues where it stopped. False if it stopped before the end."""
        self.ensure(document_id)
        todo = self.missing_images(document_id, model, digest)
        fingerprint = build_key(model, digest, IMAGE_RECIPE)
        space = self.image_space(document_id, model, digest)
        for start in range(0, len(todo), RENDER_BATCH):
            pause()  # foreground questions go first
            if cancel.is_set():
                return False
            batch = todo[start:start + RENDER_BATCH]
            try:
                images = self._visuals.crops(document_id, batch, CROP_SIDE, cancel)
            except LibraryError as exc:
                if cancel.is_set():
                    return False
                if exc.code in {"busy", "document_not_found", "document_file_missing", "sandbox_unavailable"}:
                    raise
                images = [None] * len(batch)  # these pages cannot be rendered within the limits: recorded, not retried
            if cancel.is_set():
                return False
            readable = [(row, image) for row, image in zip(batch, images) if image is not None]
            vectors: list[np.ndarray | None] = []
            if readable:
                try:
                    vectors = list(checked_image_vectors(self._backend, model, digest, [image for _row, image in readable],
                                                         keep_alive="2m"))
                except OllamaError as exc:
                    if exc.code != "model_error":
                        raise
                    vectors = self._one_by_one(model, digest, [image for _row, image in readable])
            sizes = {len(vector) for vector in vectors if vector is not None}
            if space is not None:
                sizes.add(int(space.rsplit(":", 1)[1]))
            if len(sizes) > 1:
                raise OllamaError("invalid_embeddings", "The picture embedding dimensions changed during the build.")
            if sizes:
                space = f"{fingerprint}:{sizes.pop()}"
            if space is None:
                raise OllamaError("invalid_embeddings", "No picture of this document could be embedded.")
            entries = [(row, row["region_key"], None, "render_failed") for row, image in zip(batch, images) if image is None]
            entries += [(row, row["region_key"], None if vector is None else vector.astype(np.float32).tobytes(),
                         "embed_failed" if vector is None else None) for (row, _image), vector in zip(readable, vectors)]
            if not self._store(document_id, space, "image", model, digest, IMAGE_RECIPE, entries):
                return False
        return True

    def _one_by_one(self, model: str, digest: str, images: list[str]) -> list[np.ndarray | None]:
        """A batch the model refused: find the picture it cannot take, and keep the rest."""
        vectors: list[np.ndarray | None] = []
        failures: list[OllamaError] = []
        for image in images:
            try:
                vectors.append(checked_image_vectors(self._backend, model, digest, [image], keep_alive="2m")[0])
            except OllamaError as exc:
                if exc.code != "model_error":
                    raise
                vectors.append(None)
                failures.append(exc)
        if failures and len(failures) == len(images):
            raise failures[0]  # the model, not one picture, is failing: try again later
        return vectors

    def image_vectors(self, document_id: str, space: str) -> dict[str, np.ndarray]:
        size = int(space.rsplit(":", 1)[1]) * 4
        return {key: np.frombuffer(row["embedding"], dtype=np.float32) for key, row in self._stored(document_id, space).items()
                if row["embedding"] is not None and len(row["embedding"]) == size}

    # -- finding -------------------------------------------------------------
    def candidates(self, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for document in documents:
            try:
                if self.ensure(document["id"]):
                    out += [{**row, "document_title": document["title"]} for row in self.rows(document["id"])]
            except (OllamaError, LibraryError) as exc:
                if isinstance(exc, OllamaError):
                    raise
                log.warning("figures of a document could not be listed: %s", exc.code)
            except Exception as exc:  # noqa: BLE001 - one unreadable document must not stop the answer
                log.warning("figures of a document could not be listed: %s", type(exc).__name__)
        return region_captions(out)

    def retrieve(self, question: str, documents: list[dict[str, Any]], embedder: str, hits: list[Hit],
                 visual: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """Every figure of ``documents``, best first, with the signals :func:`select` needs.

        ``visual`` is the active picture index ({"model", "digest"}). If its model has changed or cannot
        be reached, figures are ranked by their descriptions alone and say so (``pixels`` stays None).
        """
        candidates = self.candidates(documents)
        if not candidates:
            return []
        picture: dict[tuple[str, str], float] = {}
        if visual is not None:
            picture = self._picture_scores(question, candidates, visual)
        subject = question if picture else " ".join(_INTENT_WORDS.sub(" ", question).split()) or question
        captions: dict[tuple[str, str], np.ndarray] = {}
        if embedder:
            _, query_prefix = embedding_prefixes(embedder)
            digest = self._backend.embedding_digest(embedder)
            query = checked_vectors(self._backend, embedder, digest, [query_prefix + subject], keep_alive="5m")[0]
            for document_id in {item["document_id"] for item in candidates}:
                rows = [item for item in candidates if item["document_id"] == document_id]
                for key, vector in self.caption_vectors(document_id, rows, embedder, digest, len(query)).items():
                    captions[(document_id, key)] = vector
        near: dict[tuple[str, int], int] = {}
        for position, hit in enumerate(hits):
            near.setdefault((hit.document_id, hit.page), position)
        best_text = max((hit.dense for hit in hits if hit.dense is not None), default=None)
        words = {w for w in _WORD.findall(subject.casefold()) if len(w) > 2 and w not in _STOPWORDS}
        asked = {(m.group(1)[:3].casefold(), m.group(2)) for m in _NUMBERED.finditer(question)}
        # A document's own title says which document, not which of its pictures.
        titled = {word for document in documents for word in _WORD.findall(document["title"].casefold())}
        named_words = words - _KIND_WORDS - titled
        for item in candidates:
            if named_words:
                described = set(_WORD.findall(f"{item['caption']} {item['text']}".casefold()))
                item["named"] = len(named_words & described) / len(named_words)
            else:
                item["named"] = None  # the question names no subject
            at = (item["document_id"], item["region_key"])
            item["caption_score"] = float(captions[at] @ query) if at in captions else 0.0
            item["pixels"] = picture.get(at)
            item["near"] = near.get((item["document_id"], item["page"]))
            item["best_text"] = best_text
            caption_words = set(_WORD.findall(item["caption"].casefold()))
            region_caption = not item.get("shared_caption") or item.get("caption_scoped")
            item["caption_subject"] = bool(region_caption and named_words & caption_words)
            item["overlap"] = len(words & caption_words) / len(words) if words and item["caption"] else 0.0
            named = _NUMBERED.match(item.get("shared_caption") or item["caption"])
            item["numbered"] = bool(named) and (named.group(1)[:3].casefold(), named.group(2)) in asked
        return rank(candidates)

    def _picture_scores(self, question: str, candidates: list[dict[str, Any]],
                        visual: dict[str, str]) -> dict[tuple[str, str], float]:
        model, digest = visual["model"], visual["digest"]
        _, query_prefix = embedding_prefixes(model)
        try:
            query = checked_vectors(self._backend, model, digest, [query_prefix + question], keep_alive="5m")[0]
        except OllamaError as exc:
            if exc.code in {"ollama_unreachable", "ollama_timeout"}:
                raise
            log.warning("picture search is unavailable for this question: %s", exc.code)
            return {}
        space = f"{build_key(model, digest, IMAGE_RECIPE)}:{len(query)}"
        scores: dict[tuple[str, str], float] = {}
        for document_id in {item["document_id"] for item in candidates}:
            for key, vector in self.image_vectors(document_id, space).items():
                scores[(document_id, key)] = float(vector @ query)
        return scores

    def similar(self, image: str, documents: list[dict[str, Any]], visual: dict[str, str], exclude: dict[str, Any],
                floor: float, limit: int = SHOWN) -> list[dict[str, Any]]:
        """Figures that look like ``image`` (a base64 region), compared pixel space to pixel space.
        ``exclude`` is the selected region itself ({"document_id", "page", "rect"})."""
        model, digest = visual["model"], visual["digest"]
        query = checked_image_vectors(self._backend, model, digest, [image], keep_alive="5m")[0]
        space = f"{build_key(model, digest, IMAGE_RECIPE)}:{len(query)}"
        found: list[dict[str, Any]] = []
        for document in documents:
            vectors = self.image_vectors(document["id"], space)
            for row in self.rows(document["id"]):
                vector = vectors.get(row["region_key"])
                if vector is None or (row["document_id"] == exclude["document_id"] and row["page"] == exclude["page"]
                                      and _overlap(row["rect"], exclude["rect"]) >= 0.5):
                    continue
                score = float(vector @ query)
                if score >= floor:
                    found.append({**row, "document_title": document["title"], "pixels": score, "score": score})
        return sorted(found, key=lambda item: -item["score"])[:limit]


def _overlap(a: list[float], b: list[float]) -> float:
    """Intersection over union of two rectangles."""
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inside = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inside
    return inside / union if union > 0 else 0.0


def _standard(values: np.ndarray) -> np.ndarray:
    return (values - values.mean()) / (values.std() + 1e-6)


def rank(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best first. With picture scores: the measured fusion. Without: meaning of the description,
    caption words, closeness to the matching passages, size and an exact figure number."""
    if not candidates:
        return []
    if any(item["pixels"] is not None for item in candidates):
        captions = _standard(np.array([item["caption_score"] for item in candidates]))
        seen = [item["pixels"] for item in candidates if item["pixels"] is not None]
        mean, spread = float(np.mean(seen)), float(np.std(seen)) + 1e-6
        for item, caption in zip(candidates, captions):
            # A picture not yet embedded stands where its description puts it, not at the bottom.
            pixels = (item["pixels"] - mean) / spread if item["pixels"] is not None else caption
            item["score"] = float(pixels + CAPTION_WEIGHT * caption + WORD_WEIGHT * item["overlap"]) + (100.0 if item["numbered"] else 0.0)
    else:
        for item in candidates:
            score = item["caption_score"]
            if item["near"] is not None:
                score += 0.12 if item["near"] < 2 else 0.06
            if item["caption"]:
                score += 0.05 + 0.2 * item["overlap"]
            if item["numbered"]:
                score += 1.0  # "explain Figure 3" means Figure 3
            item["score"] = score + 0.2 * min(item["area"], 0.25)
    return sorted(candidates, key=lambda item: -item["score"])


def _requested(item: dict[str, Any], calibration: Calibration) -> bool:
    """Close enough to what was asked for to be worth showing."""
    if item["numbered"]:
        return True
    if item["pixels"] is None:
        return item["overlap"] >= 0.5
    return item["pixels"] >= calibration.floor or (item["overlap"] >= 0.5 and item["pixels"] >= calibration.floor - 0.02)


def _worth_adding(item: dict[str, Any], calibration: Calibration) -> bool:
    """Good enough to add to an answer nobody asked to illustrate: unmistakable on its pixels, or a
    fair match that the text agrees with (beside a leading passage, and sharing its caption's words or
    meaning)."""
    if item["numbered"]:
        return True
    if item["pixels"] is None:
        return False
    if item["pixels"] >= calibration.strong:
        return True
    agrees = item["overlap"] >= 0.3 or (item["best_text"] is not None and bool(item["caption"])
                                        and item["caption_score"] >= item["best_text"] - 0.05)
    return item["near"] is not None and item["near"] <= 1 and item["pixels"] >= calibration.support and agrees


def _per_document_first(ranked: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    for item in ranked:  # first, the best of each document
        if len(chosen) < limit and all(other["document_id"] != item["document_id"] for other in chosen):
            chosen.append(item)
    for item in ranked:
        if len(chosen) >= limit:
            break
        if item not in chosen:
            chosen.append(item)
    return sorted(chosen, key=lambda item: -item["score"])


def select(ranked: list[dict[str, Any]], question: str, *, asked: bool, calibration: Calibration | None,
           limit: int = SHOWN) -> list[dict[str, Any]]:
    """The figures to show, from :func:`rank`'s list. It may be none: an unrelated picture is never
    shown to fill a place.

    * Pictures asked for, with measured thresholds: those that reach them.
    * Pictures asked for without picture search: found by their descriptions. When the question names a
      subject, some word of it must be in a picture's caption, printed words or nearby text.
    * Pictures asked for from a picture model without thresholds: the best ranked.
    * Not asked: only what clears the stricter bar, at most :data:`UNASKED`, and never for a question
      after a single fact. Without measured thresholds nothing is added unasked.
    """
    visual = any(item["pixels"] is not None for item in ranked)
    if asked:
        numbered = [item for item in ranked if item["numbered"]]
        if numbered:
            return _per_document_first(numbered, limit)
        if not visual:
            eligible = [item for item in ranked
                        if item["numbered"] or item.get("named") is None or item["named"] > 0]
        elif calibration is None:
            return _per_document_first(ranked, limit)
        else:
            eligible = [item for item in ranked if _requested(item, calibration)]
            # Preserve the leading pixel match and the best candidate from each document.
            # A weaker figure from the same document needs corroboration when the leader
            # already matches the named subject. Shared captions may describe several panels.
            leading: dict[str, dict[str, Any]] = {}
            shared: set[tuple[str, int, str]] = set()
            distinct = []
            compare = re.search(r"\b(?:compare|contrast|both|each|panels)\b", question, re.IGNORECASE)
            for item in eligible:
                first = leading.setdefault(item["document_id"], item)
                if not compare and item.get("shared_caption") and not item.get("caption_scoped"):
                    group = (item["document_id"], item["page"], item["shared_caption"])
                    if group in shared:
                        continue
                    shared.add(group)
                if first is not item and first.get("named") and not item["numbered"]:
                    if item.get("named") == 0 and (item["pixels"] is None or item["pixels"] < calibration.strong):
                        continue
                    if (not compare and item.get("page") == first.get("page") and item.get("caption")
                            and item["caption"] == first.get("caption") and item["pixels"] is not None
                            and item["pixels"] < calibration.strong):
                        continue
                distinct.append(item)
            eligible = distinct
    else:
        if not visual or calibration is None or is_lookup(question):
            return []
        eligible = [item for item in ranked if _worth_adding(item, calibration)]
        limit = min(limit, UNASKED)
    if not eligible:
        return []
    if asked and wants_subject_gallery(question):
        seen_documents: set[str] = set()
        matching = []
        for item in eligible:
            document_id = item["document_id"]
            if document_id not in seen_documents or item.get("caption_subject"):
                matching.append(item)
            seen_documents.add(document_id)
        eligible = matching
    chosen = _per_document_first(eligible, limit)
    best = max(item["score"] for item in chosen)
    # The tail is trimmed, but a document's only figure stays: a comparison needs each side.
    return [item for index, item in enumerate(chosen)
            if item["score"] >= best - TAIL or sum(other["document_id"] == item["document_id"] for other in chosen) == 1]


def public(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in {"vector"}}


# -- what the vision model is asked about one figure --------------------------
EXAMINE_SYSTEM = (
    "You look at one picture taken from a PDF and report what is visibly in it, to help answer a question. "
    "In 2 to 4 short sentences, say what is shown, including labels, values or parts you can actually read. "
    "If something asked about is not visible or cannot be read, say so. Never guess, and do not repeat the question."
)


def examine_prompt(question: str, caption: str, inside: str = "") -> str:
    lines = [f"Question the reader is asking: {question[:500]}"]
    if caption:
        lines.append(f"The picture's caption on the page: {caption[:400]}")
    if inside:
        lines.append(f"Text printed inside it, from the PDF: {inside[:500]}")
    lines.append("What does this picture show?")
    return "\n".join(lines)
