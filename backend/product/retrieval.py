"""Hybrid passage retrieval over the documents attached to a conversation.

Dense similarity (Ollama embeddings, cosine) and lexical relevance (SQLite
FTS5 BM25) are fused with reciprocal-rank fusion. Results are balanced across
documents so a comparison question receives evidence from each document.

Vectors are loaded per document into a bounded in-memory cache and dropped
when the document is re-indexed; the lexical index lives in SQLite, so no
per-query rebuilding is needed.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import re
import threading
from typing import Any

import numpy as np

from .db import Database, loads
from .ollama import OllamaClient, embedding_prefixes


_RRF_K = 60
_CANDIDATES = 40
_CACHE_BYTES = 384 * 1024 * 1024
_TOKEN = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = frozenset("""
a an and are as at be but by can could did do does for from had has have how i if in into is it its me my
not of on or our so than that the their them then there these they this to was we were what when where which
who whom why will with would you your about tell explain describe summarize summarise compare document documents
paper pdf please give show list between say says said
""".split())


@dataclass
class Hit:
    chunk_id: int
    document_id: str
    document_title: str
    page: int
    text: str
    rects: list[list[float]]
    score: float
    dense: float | None = None
    lexical_rank: int | None = None
    matched: set[str] = field(default_factory=set)


def lexical_query(question: str) -> str | None:
    tokens: list[str] = []
    for token in _TOKEN.findall(question.lower()):
        if (len(token) < 2 and not token.isdigit()) or token in _STOPWORDS or token in tokens:
            continue
        tokens.append(token)
        if len(tokens) >= 32:
            break
    if not tokens:
        return None
    # Quoting makes every token a literal phrase, so FTS5 syntax in user text is inert.
    return " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)


class Retriever:
    def __init__(self, db: Database, ollama: OllamaClient) -> None:
        self._db = db
        self._ollama = ollama
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, str, float], tuple[np.ndarray, np.ndarray]] = OrderedDict()
        self._cache_bytes = 0

    def _vectors(self, document_id: str, model: str, indexed_at: float) -> tuple[np.ndarray, np.ndarray]:
        key = (document_id, model, indexed_at)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id, embedding FROM chunks WHERE document_id = ? AND embedding IS NOT NULL ORDER BY ordinal",
                (document_id,),
            ).fetchall()
        if not rows:
            return np.zeros(0, dtype=np.int64), np.zeros((0, 0), dtype=np.float32)
        ids = np.fromiter((row["id"] for row in rows), dtype=np.int64, count=len(rows))
        matrix = np.vstack([np.frombuffer(row["embedding"], dtype=np.float32) for row in rows])
        with self._lock:
            for stale in [k for k in self._cache if k[0] == document_id and k != key]:
                old_ids, old_matrix = self._cache.pop(stale)
                self._cache_bytes -= old_ids.nbytes + old_matrix.nbytes
            self._cache[key] = (ids, matrix)
            self._cache_bytes += ids.nbytes + matrix.nbytes
            while self._cache_bytes > _CACHE_BYTES and len(self._cache) > 1:
                _, (old_ids, old_matrix) = self._cache.popitem(last=False)
                self._cache_bytes -= old_ids.nbytes + old_matrix.nbytes
        return ids, matrix

    def forget(self, document_id: str) -> None:
        with self._lock:
            for key in [k for k in self._cache if k[0] == document_id]:
                ids, matrix = self._cache.pop(key)
                self._cache_bytes -= ids.nbytes + matrix.nbytes

    def search(self, queries: list[str], documents: list[dict[str, Any]], model: str, limit: int) -> list[Hit]:
        """Return up to ``limit`` passages from ``documents`` (ready, embedded with ``model``)."""
        if not documents or not queries:
            return []
        doc_ids = [doc["id"] for doc in documents]
        titles = {doc["id"]: doc["title"] for doc in documents}
        fused: dict[int, float] = {}
        dense_score: dict[int, float] = {}
        lexical_rank: dict[int, int] = {}

        # Dense: one embedding call for all query variants.
        _, query_prefix = embedding_prefixes(model)
        query_vectors = self._ollama.embed(model, [query_prefix + query for query in queries], keep_alive="5m")
        for weight, raw in zip([1.0] + [0.6] * (len(queries) - 1), query_vectors):
            vector = np.asarray(raw, dtype=np.float32)
            norm = float(np.linalg.norm(vector)) or 1.0
            vector = vector / norm
            id_parts, score_parts = [], []
            for doc in documents:
                ids, matrix = self._vectors(doc["id"], model, float(doc["indexed_at"] or 0))
                if matrix.size and matrix.shape[1] == vector.shape[0]:
                    id_parts.append(ids)
                    score_parts.append(matrix @ vector)
            if not id_parts:
                continue
            all_ids = np.concatenate(id_parts)
            all_scores = np.concatenate(score_parts)
            top = np.argsort(-all_scores)[:_CANDIDATES]
            for rank, position in enumerate(top):
                chunk_id = int(all_ids[position])
                fused[chunk_id] = fused.get(chunk_id, 0.0) + weight / (_RRF_K + rank + 1)
                dense_score[chunk_id] = max(dense_score.get(chunk_id, -1.0), float(all_scores[position]))

        # Lexical: BM25 over the same documents.
        expression = lexical_query(queries[0])
        if expression:
            placeholders = ",".join("?" for _ in doc_ids)
            with self._db.connect() as conn:
                rows = conn.execute(
                    f"SELECT chunks.id AS id FROM chunks_fts JOIN chunks ON chunks.id = chunks_fts.rowid "
                    f"WHERE chunks_fts MATCH ? AND chunks.document_id IN ({placeholders}) "
                    f"ORDER BY bm25(chunks_fts) LIMIT {_CANDIDATES}",
                    (expression, *doc_ids),
                ).fetchall()
            for rank, row in enumerate(rows):
                chunk_id = int(row["id"])
                lexical_rank[chunk_id] = rank + 1
                fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (_RRF_K + rank + 1)

        if not fused:
            return []
        ranked = sorted(fused, key=lambda chunk_id: -fused[chunk_id])[: _CANDIDATES * 2]
        placeholders = ",".join("?" for _ in ranked)
        scope = ",".join("?" for _ in doc_ids)
        with self._db.connect() as conn:
            # Re-check the document scope: a passage outside the conversation's
            # documents is never returned, whatever the vector cache holds.
            rows = {row["id"]: row for row in conn.execute(
                f"SELECT id, document_id, page, text, rects FROM chunks WHERE id IN ({placeholders}) "
                f"AND document_id IN ({scope})", (*ranked, *doc_ids))}
        hits = [
            Hit(chunk_id, rows[chunk_id]["document_id"], titles.get(rows[chunk_id]["document_id"], ""), rows[chunk_id]["page"],
                rows[chunk_id]["text"], loads(rows[chunk_id]["rects"], []), fused[chunk_id],
                dense_score.get(chunk_id), lexical_rank.get(chunk_id))
            for chunk_id in ranked if chunk_id in rows
        ]
        return balance(hits, limit, len(documents))


def balance(hits: list[Hit], limit: int, document_count: int) -> list[Hit]:
    """Keep fused order, but give every document with evidence a fair share."""
    if document_count <= 1:
        return _dedupe(hits)[:limit]
    hits = _dedupe(hits)
    share = max(1, limit // document_count)
    chosen: list[Hit] = []
    per_document: dict[str, int] = {}
    for hit in hits:  # first pass: each document's best passages up to its share
        if per_document.get(hit.document_id, 0) < share:
            chosen.append(hit)
            per_document[hit.document_id] = per_document.get(hit.document_id, 0) + 1
    for hit in hits:  # second pass: fill by overall relevance
        if len(chosen) >= limit:
            break
        if hit not in chosen:
            chosen.append(hit)
    chosen = chosen[:limit]
    order = {id(hit): position for position, hit in enumerate(hits)}
    return sorted(chosen, key=lambda hit: order[id(hit)])


def _dedupe(hits: list[Hit]) -> list[Hit]:
    seen: set[str] = set()
    result: list[Hit] = []
    for hit in hits:
        key = " ".join(hit.text.split()).casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(hit)
    return result
