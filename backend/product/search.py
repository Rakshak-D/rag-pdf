"""Search across everything the user keeps: passages, conversations, notes, titles.

Passages are found by meaning and by wording: the hybrid retriever ranks them
(dense similarity plus BM25), and when Ollama is unavailable the search falls
back to wording alone and says so. Searching the library is an explicit user
action, so it covers every ready document, unlike answers, which only ever
use the documents attached to a conversation.
"""

from __future__ import annotations

import re
from typing import Any

from .db import Database, loads
from .library import DOCUMENT_COLUMNS, public_document
from .ollama import OllamaClient, OllamaError
from .retrieval import Retriever, lexical_query
from .embedding import active_model
from .settings import SettingsStore


MAX_QUERY = 300
_TOKEN = re.compile(r"\w+", re.UNICODE)


def _like(query: str) -> str:
    return "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def terms(query: str) -> list[str]:
    """The words a result view highlights."""
    seen: list[str] = []
    for token in _TOKEN.findall(query.casefold()):
        if (len(token) > 1 or token.isdigit()) and token not in seen:
            seen.append(token)
    return seen[:16]


class Search:
    def __init__(self, db: Database, ollama: OllamaClient, retriever: Retriever, settings: SettingsStore) -> None:
        self._db = db
        self._ollama = ollama
        self._retriever = retriever
        self._settings = settings

    def run(self, query: str, scope: str = "all", limit: int = 30, *, allow_cloud: bool = True) -> dict[str, Any]:
        query = " ".join(query.split())[:MAX_QUERY]
        result: dict[str, Any] = {"query": query, "terms": terms(query), "passages": [], "documents": [],
                                  "conversations": [], "notes": [], "semantic": False}
        if not query:
            return result
        if scope in {"all", "passages"}:
            result["passages"], result["semantic"] = self.passages(query, limit, allow_cloud=allow_cloud)
        if scope in {"all", "documents"}:
            result["documents"] = self.documents(query)
        if scope in {"all", "conversations"}:
            result["conversations"] = self.conversations(query)
        if scope in {"all", "notes"}:
            result["notes"] = self.notes(query)
        return result

    def passages(self, query: str, limit: int, *, allow_cloud: bool = True) -> tuple[list[dict[str, Any]], bool]:
        with self._db.connect() as conn:
            ready = [public_document(row) for row in conn.execute(
                f"SELECT {DOCUMENT_COLUMNS} FROM documents d WHERE d.status = 'ready' AND d.chunk_count > 0")]
        if not ready:
            return [], False
        try:
            settings = self._settings.get()
            embedder = None if settings.keyword_only else active_model(self._db, self._retriever.models(), settings.embedding_model)
            embedded = [doc for doc in ready if embedder and doc["embedding_model"] == embedder]
            if embedder and embedded and (allow_cloud or not embedder.startswith("cloud:")):
                hits = self._retriever.search([query], embedded, embedder, limit * 2, balanced=False)
                ids = {doc["id"] for doc in embedded}
                rest = [doc for doc in ready if doc["id"] not in ids]
                payload = [self._hit(hit) for hit in hits]
                if rest:
                    payload = payload + self._lexical(query, rest, limit)
                return distinct(payload)[:limit], any(hit.dense is not None for hit in hits)
        except OllamaError:
            pass
        return distinct(self._lexical(query, ready, limit * 2))[:limit], False

    @staticmethod
    def _hit(hit: Any) -> dict[str, Any]:
        return {"chunk_id": hit.chunk_id, "document_id": hit.document_id, "document_title": hit.document_title,
                "page": hit.page, "text": hit.text, "rects": hit.rects,
                "match": "both" if hit.lexical_rank and hit.dense is not None else "wording" if hit.lexical_rank else "meaning"}

    def _lexical(self, query: str, documents: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        expression = lexical_query(query)
        if not expression:
            return []
        titles = {doc["id"]: doc["title"] for doc in documents}
        placeholders = ",".join("?" for _ in titles)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT c.id, c.document_id, c.page, c.text, c.rects FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
                f"WHERE chunks_fts MATCH ? AND c.document_id IN ({placeholders}) ORDER BY bm25(chunks_fts) LIMIT ?",
                (expression, *titles, limit)).fetchall()
        return [{"chunk_id": row["id"], "document_id": row["document_id"], "document_title": titles[row["document_id"]],
                 "page": row["page"], "text": row["text"], "rects": loads(row["rects"], []), "match": "wording"} for row in rows]

    def documents(self, query: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT {DOCUMENT_COLUMNS} FROM documents d WHERE d.title LIKE ? ESCAPE '\\' OR d.filename LIKE ? ESCAPE '\\' "
                "ORDER BY d.updated_at DESC LIMIT 12", (_like(query), _like(query))).fetchall()
        return [public_document(row) for row in rows]

    def conversations(self, query: str) -> list[dict[str, Any]]:
        expression = lexical_query(query)
        found: dict[str, dict[str, Any]] = {}
        with self._db.connect() as conn:
            for row in conn.execute("SELECT id, title, updated_at FROM conversations WHERE title LIKE ? ESCAPE '\\' "
                                    "ORDER BY updated_at DESC LIMIT 12", (_like(query),)):
                found[row["id"]] = {"id": row["id"], "title": row["title"], "updated_at": row["updated_at"],
                                    "message_id": None, "snippet": None}
            if expression:
                rows = conn.execute(
                    "SELECT m.id AS message_id, m.conversation_id, m.content, c.title, c.updated_at "
                    "FROM messages_fts JOIN messages m ON m.rowid = messages_fts.rowid JOIN conversations c ON c.id = m.conversation_id "
                    "WHERE messages_fts MATCH ? ORDER BY bm25(messages_fts) LIMIT 40", (expression,)).fetchall()
                for row in rows:
                    if row["conversation_id"] in found and found[row["conversation_id"]]["snippet"]:
                        continue
                    entry = found.setdefault(row["conversation_id"], {"id": row["conversation_id"], "title": row["title"],
                                                                       "updated_at": row["updated_at"]})
                    entry["message_id"] = row["message_id"]
                    entry["snippet"] = _snippet(row["content"], terms(query))
        return list(found.values())[:12]

    def notes(self, query: str) -> list[dict[str, Any]]:
        from .notes import NotesStore

        return NotesStore(self._db).list(query=query, limit=12)


def distinct(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop passages that mostly repeat a better-ranked one on the same page.

    Neighbouring passages overlap by a few sentences, so one sentence can make
    both rank; the list should show each place once.
    """
    kept: list[tuple[dict[str, Any], set[str], str]] = []
    for hit in hits:
        words = set(_TOKEN.findall(hit["text"].casefold()))
        flat = " ".join(hit["text"].split()).casefold()
        duplicate = False
        for other, seen, other_flat in kept:
            if other["document_id"] != hit["document_id"] or abs(other["page"] - hit["page"]) > 1:
                continue
            # Mostly the same words, or a long run of identical text (the overlap of neighbours).
            if len(words & seen) >= 0.5 * min(len(words), len(seen)) or _shared_run(flat, other_flat) >= 120:
                duplicate = True
                break
        if not duplicate:
            kept.append((hit, words, flat))
    return [hit for hit, _, _ in kept]


def _shared_run(a: str, b: str) -> int:
    """Length of the overlap where one passage ends and the next begins (either order)."""
    best = 0
    for first, second in ((a, b), (b, a)):
        for size in (400, 300, 200, 120):
            if len(first) >= size and first[-size:] in second:
                best = max(best, size)
                break
    return best


def _snippet(text: str, words: list[str], width: int = 180) -> str:
    """A window of ``text`` around the first matched word."""
    flat = " ".join(text.split())
    lowered = flat.casefold()
    positions = [lowered.find(word) for word in words if lowered.find(word) >= 0]
    start = max(0, min(positions) - width // 3) if positions else 0
    piece = flat[start:start + width]
    return ("…" if start > 0 else "") + piece + ("…" if start + width < len(flat) else "")
