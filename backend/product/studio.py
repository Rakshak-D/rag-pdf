"""Document tools built on the same grounded pipeline as chat.

* **Overview**: a summary, key points and questions for one document, written
  from passages sampled across it. Every key point must cite a passage.
* **Flashcards**: question/answer cards written from passages (or from the
  user's own highlights). A card is kept only if its answer is supported by
  the wording of the passage it cites.
* **Compare**: the same fields extracted from several documents into one
  table. Each cell is answered from that document's passages only, and a field
  a document does not state is recorded as not stated rather than guessed.

All generation is on demand, uses the conversation answer slots (so it never
competes with more model streams than chat allows), is cancelled when the
browser stops listening, and validates the model's JSON before storing it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import csv
import hashlib
import io
import json
import logging
import math
import re
import secrets
from typing import Any

from starlette.concurrency import run_in_threadpool

from . import extraction, verification
from .jobs import ComparisonJobs
from .chat import ChatError, ChatService, clean_rects, normalize_citations
from .db import Database, dumps, loads, now
from .library import DOCUMENT_COLUMNS, LibraryError, public_document, valid_document_id
from .ollama import OllamaClient, OllamaError
from .retrieval import _STOPWORDS, Retriever
from .embedding import active_model
from .settings import SettingsStore
from .visuals import Visuals


log = logging.getLogger("rag_pdf.studio")
_WORD = re.compile(r"\w+", re.UNICODE)
_ID = re.compile(r"^[0-9a-f]{20}$")
MAX_FIELDS = 12
MAX_COMPARE_DOCUMENTS = 10
MAX_CARDS = 40
MAX_DECK_CARDS = 500  # including cards the reader adds one at a time
# Leitner intervals (days) per box; box 0 holds new cards.
INTERVALS = (0, 1, 2, 4, 8, 16, 32, 64)
# Placeholder values small models write instead of leaving a field blank.
_NO_VALUE = {"", "false", "none", "null", "n/a", "na", "empty", "empty string", "not stated", "not found", "unknown",
             "not mentioned", "not specified", "not available"}


class StudioError(ChatError):
    pass


EXTRACT_SCHEMA = {"type": "object", "properties": {"found": {"type": "boolean"}, "value": {"type": "string"},
                                                   "excerpt": {"type": "integer"}}, "required": ["found", "value", "excerpt"]}
EXTRACT_SYSTEM = ("You extract one field from numbered excerpts of one document. Give the value as stated, briefly. "
                  "If the excerpts do not state it, set found to false and value to an empty string. Never guess.")
# Errors after which no further cell can be answered in this run.
_STOPPING = {"ollama_unreachable", "no_chat_model", "chat_model_missing", "shutting_down", "cancelled"}
# How much of a value's wording a passage must carry.
CONFIRMED = 0.5
PARTIAL = 0.2


def _field_queries(field: str) -> list[str]:
    """The field as typed, plus a question form: short labels ("Mass") embed poorly on their own."""
    plain = field.strip()
    return [plain, f"What is the {plain[:1].lower() + plain[1:]}?"]


def judge_extraction(field: str, data: dict[str, Any], passages: list[dict[str, Any]]) -> dict[str, Any]:
    """Sort a model's extraction by the wording of the passages it was given. Wording alone never
    verifies a value: :mod:`verification` then checks the relationship.

    * found, ``relation_unchecked``: a passage carries the value's wording (the citation moves to it if
      the model cited another), and the relationship is still to be checked;
    * not_found, ``wrong_units``: the value is a different kind of quantity from the one asked for;
    * found, ``partial``: some of the wording is there, so the value needs a look;
    * found, ``unsupported``: the model asserted a value no passage supports;
    * not_found, ``not_stated``: the model found nothing in the passages searched.
    """
    value = " ".join(str(data.get("value", "")).split())[:600]
    if value.casefold().strip(" .") in _NO_VALUE or value.casefold().strip(" .:") == field.casefold():
        value = ""
    if not value:
        if isinstance(data.get("found"), bool):
            return {"status": "not_found", "value": "", "reason": "not_stated"}
        return {"status": "failed", "value": "The model's reply could not be checked.", "reason": "unreadable_reply"}
    if verification.wrong_units(field, value):
        return {"status": "not_found", "value": "", "reason": "wrong_units"}
    excerpt = data.get("excerpt")
    cited = passages[excerpt - 1] if isinstance(excerpt, int) and 1 <= excerpt <= len(passages) else None
    scored = sorted(((support(value, passage["text"]), position, passage) for position, passage in enumerate(passages)),
                    key=lambda item: (-item[0], item[1]))
    cited_score = support(value, cited["text"]) if cited is not None else 0.0
    best_score, _, best = scored[0]
    # Prefer the cited passage when it is as good as any other.
    chosen, score = (cited, cited_score) if cited is not None and cited_score >= best_score else (best, best_score)
    evidence = {"page": chosen["page"], "quote": chosen["text"], "rects": chosen["rects"]}
    if score >= CONFIRMED:
        # Matching words are not proof: a figure must be printed in the passage, and a date must be a date.
        doubt = extraction.check_form(field, value, chosen["text"])
        return {"status": "found", "value": value, "verified": False, "reason": doubt or "relation_unchecked", **evidence}
    if score >= PARTIAL:
        return {"status": "found", "value": value, "verified": False, "reason": "partial", **evidence}
    if cited is None and data.get("found") is not True:
        return {"status": "not_found", "value": "", "reason": "not_stated"}
    # Shown, but as a claim no passage backs; the cited passage (if any) stays inspectable.
    shown = {"page": cited["page"], "quote": cited["text"], "rects": cited["rects"]} if cited is not None else {}
    return {"status": "found", "value": value, "verified": False, "reason": "unsupported", **shown}


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def content_tokens(text: str) -> set[str]:
    # "1,850" and "1850" are the same number.
    plain = re.sub(r"(?<=[0-9]),(?=[0-9]{3}(?![0-9]))", "", text.casefold())
    return {token for token in _WORD.findall(plain)
            if (len(token) > 2 or token.isdigit()) and token not in _STOPWORDS}


def support(claim: str, passage: str) -> float:
    """Share of the claim's content words found in the passage (a prefix match allows inflection)."""
    tokens = content_tokens(claim)
    if not tokens:
        return 0.0
    passage_tokens = content_tokens(passage)
    stems = {token[:5] for token in passage_tokens if len(token) >= 5}
    hits = sum(1 for token in tokens if token in passage_tokens or (len(token) >= 5 and token[:5] in stems))
    return hits / len(tokens)


def _parse(reply: str) -> dict[str, Any]:
    try:
        value = json.loads(reply)
    except ValueError as exc:
        raise OllamaError("model_output_invalid", "The model's reply could not be read. Try again.") from exc
    if not isinstance(value, dict):
        raise OllamaError("model_output_invalid", "The model's reply could not be read. Try again.")
    return value


def _excerpts(passages: list[dict[str, Any]]) -> str:
    return "\n\n".join(f"[{index}] (page {item['page']}) {item['text']}" for index, item in enumerate(passages, start=1))


def _source(n: int, item: dict[str, Any], cited: bool) -> dict[str, Any]:
    return {"n": n, "document_id": item["document_id"], "document_title": item["document_title"], "page": item["page"],
            "text": item["text"], "rects": item["rects"], "cited": cited}


class Studio:
    def __init__(self, db: Database, ollama: OllamaClient, retriever: Retriever, settings: SettingsStore,
                 chat: ChatService, visuals: Visuals | None = None) -> None:
        self._visuals = visuals
        self._db = db
        self.jobs = ComparisonJobs(db, self)
        self._ollama = ollama
        self._retriever = retriever
        self._settings = settings
        self._chat = chat

    # -- shared ---------------------------------------------------------
    def _document(self, document_id: str) -> dict[str, Any]:
        if not valid_document_id(document_id):
            raise LibraryError("document_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute(f"SELECT {DOCUMENT_COLUMNS} FROM documents d WHERE d.id = ?", (document_id,)).fetchone()
        if row is None:
            raise LibraryError("document_not_found", 404)
        return public_document(row)

    @staticmethod
    def _require_ready(document: dict[str, Any]) -> None:
        if document["status"] != "ready":
            raise StudioError("document_not_ready", 409, f"“{document['title']}” is still being prepared.")
        if not document["chunk_count"]:
            raise StudioError("document_no_text", 409, f"“{document['title']}” has no searchable text.")

    def sample(self, document: dict[str, Any], count: int, budget_chars: int) -> list[dict[str, Any]]:
        """Passages spread evenly across the document, skipping fragments, within a character budget."""
        with self._db.connect() as conn:
            rows = conn.execute("SELECT id, page, text, rects FROM chunks WHERE document_id = ? ORDER BY ordinal",
                                (document["id"],)).fetchall()
        usable = [row for row in rows if len(row["text"].split()) >= 25] or list(rows)
        if not usable:
            return []
        step = max(1.0, len(usable) / count)
        picked, used, position = [], 0, 0.0
        while int(position) < len(usable) and len(picked) < count:
            row = usable[int(position)]
            cost = len(row["text"]) + 40
            if picked and used + cost > budget_chars:
                break
            picked.append({"chunk_id": row["id"], "document_id": document["id"], "document_title": document["title"],
                           "page": row["page"], "text": row["text"], "rects": loads(row["rects"], [])})
            used += cost
            position += step
        return picked

    # -- overview -------------------------------------------------------
    def find_overview(self, document_id: str) -> dict[str, Any] | None:
        try:
            return self.get_overview(document_id)
        except LibraryError as exc:
            if exc.code == "overview_not_found":
                return None
            raise

    def get_overview(self, document_id: str) -> dict[str, Any]:
        document = self._document(document_id)
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM overviews WHERE document_id = ?", (document_id,)).fetchone()
        if row is None:
            raise LibraryError("overview_not_found", 404)
        return self._overview_payload(row, document)

    @staticmethod
    def _overview_payload(row: Any, document: dict[str, Any]) -> dict[str, Any]:
        return {"document_id": row["document_id"], "model": row["model"], "summary": row["summary"],
                "key_points": loads(row["key_points"], []), "questions": loads(row["questions"], []),
                "sources": loads(row["sources"], []), "created_at": row["created_at"],
                "stale": row["indexed_at"] != document["indexed_at"]}

    async def overview(self, document_id: str) -> AsyncIterator[dict[str, Any]]:
        document = await run_in_threadpool(self._document, document_id)
        self._require_ready(document)
        model, _ = await self._chat.chat_model()
        settings = await run_in_threadpool(self._settings.get)
        yield {"type": "progress", "stage": "reading"}
        budget = max(3000, int((settings.context_window - 2200) * 3.0))
        passages = await run_in_threadpool(self.sample, document, 14, budget)
        schema = {"type": "object", "properties": {
            "summary": {"type": "string"},
            "key_points": {"type": "array", "items": {"type": "string"}},
            "questions": {"type": "array", "items": {"type": "string"}}},
            "required": ["summary", "key_points", "questions"]}
        system = ("You summarize documents faithfully, using only the numbered excerpts. "
                  "Cite excerpts with their number in square brackets, like [2]. Do not add outside knowledge.")
        prompt = (f"Document: “{document['title']}”\n\nExcerpts (sampled across the document):\n{_excerpts(passages)}\n\n"
                  "Write: a summary of 2 to 3 sentences with citations; 4 to 6 key points, each one full sentence ending "
                  "with its citation like [3]; and 4 questions a reader could ask that these excerpts answer.")
        yield {"type": "progress", "stage": "writing", "passages": len(passages)}
        reply = await self._chat.complete_json(model, [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                               schema, settings=settings, max_tokens=900)
        data = _parse(reply)
        count = len(passages)
        summary, summary_cited = normalize_citations(str(data.get("summary", "")).strip(), count)
        cited: set[int] = set(summary_cited)
        points: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in data.get("key_points", []) if isinstance(data.get("key_points"), list) else []:
            text, numbers = normalize_citations(str(raw).strip(), count)
            plain = re.sub(r"\[\d+\]", "", text).strip()
            if not numbers or len(plain.split()) < 5 or plain.casefold() in seen:
                continue
            evidence = " ".join(passages[n - 1]["text"] for n in numbers)
            if support(plain, evidence) < 0.4:
                continue  # the cited passage does not carry this point's wording
            seen.add(plain.casefold())
            points.append({"text": text, "cited": numbers})
            cited.update(numbers)
            if len(points) >= 7:
                break
        questions = []
        for raw in data.get("questions", []) if isinstance(data.get("questions"), list) else []:
            question = " ".join(str(raw).split())
            if 10 <= len(question) <= 200 and question.endswith("?") and question not in questions:
                questions.append(question)
        if not summary or not points:
            raise OllamaError("overview_failed", "The model could not write a grounded overview of this document. Try again.")
        sources = [_source(n, item, n in cited) for n, item in enumerate(passages, start=1)]
        stamp = now()

        def store() -> dict[str, Any]:
            with self._db.transaction() as conn:
                if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is None:
                    raise LibraryError("document_not_found", 404)
                conn.execute(
                    "INSERT INTO overviews(document_id, model, summary, key_points, questions, sources, indexed_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(document_id) DO UPDATE SET model=excluded.model, "
                    "summary=excluded.summary, key_points=excluded.key_points, questions=excluded.questions, "
                    "sources=excluded.sources, indexed_at=excluded.indexed_at, created_at=excluded.created_at",
                    (document_id, model, summary, dumps(points), dumps(questions[:6]), dumps(sources), document["indexed_at"], stamp))
            return self.get_overview(document_id)

        yield {"type": "done", "overview": await run_in_threadpool(store)}

    # -- decks ----------------------------------------------------------
    def decks(self) -> list[dict[str, Any]]:
        stamp = now()
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT d.*, (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id) AS total, "
                "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.due_at <= ?) AS due, "
                "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.reviews = 0) AS new, "
                "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.lapses > 0) AS difficult, "
                "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.box >= 4) AS settled, "
                "(SELECT MIN(due_at) FROM cards c WHERE c.deck_id = d.id AND c.due_at > ?) AS next_due "
                "FROM decks d ORDER BY d.updated_at DESC", (stamp, stamp)).fetchall()
        return [{"id": row["id"], "title": row["title"], "document_ids": loads(row["document_ids"], []),
                 "created_at": row["created_at"], "updated_at": row["updated_at"],
                 "total": row["total"], "due": row["due"], "new": row["new"], "difficult": row["difficult"],
                 "settled": row["settled"], "next_due": row["next_due"]} for row in rows]

    def deck(self, deck_id: str) -> dict[str, Any]:
        if not valid_id(deck_id):
            raise LibraryError("deck_not_found", 404)
        summary = next((deck for deck in self.decks() if deck["id"] == deck_id), None)
        if summary is None:
            raise LibraryError("deck_not_found", 404)
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM cards WHERE deck_id = ? ORDER BY ordinal", (deck_id,)).fetchall()
        return {**summary, "cards": [self._card(row) for row in rows]}

    @staticmethod
    def _card(row: Any) -> dict[str, Any]:
        return {"id": row["id"], "front": row["front"], "back": row["back"], "document_id": row["document_id"],
                "document_title": row["document_title"], "page": row["page"], "quote": row["quote"],
                "rects": loads(row["rects"], []), "box": row["box"], "due_at": row["due_at"], "reviews": row["reviews"],
                "lapses": row["lapses"], "reviewed_at": row["reviewed_at"], "visual": bool(row["visual"]),
                "shape": loads(row["shape"], None) if row["shape"] else None}

    def add_card(self, payload: dict[str, Any], figure: dict[str, Any] | None = None) -> dict[str, Any]:
        """A card the reader writes, into an existing deck or a new one. It may keep the passage or
        picture it came from. ``figure`` is the server's own reading of the region (never the request's):
        ``rect``, ``shape`` and ``caption``."""
        front, back = payload.get("front"), payload.get("back")
        if not all(isinstance(v, str) and v.strip() and len(v) <= 1000 for v in (front, back)):
            raise LibraryError("card_invalid", 400, "A card needs a question and an answer of up to 1,000 characters.")
        visual = bool(payload.get("visual"))
        if visual != (figure is not None):
            raise LibraryError("card_invalid", 400)
        document_id, page = payload.get("document_id"), payload.get("page")
        quote = payload.get("quote", "")
        if not isinstance(quote, str) or len(quote) > 4000:
            raise LibraryError("card_invalid", 400, "The passage kept with a card can hold up to 4,000 characters.")
        if document_id is not None:
            if not valid_document_id(document_id):
                raise LibraryError("document_not_found", 404)
            if not isinstance(page, int) or isinstance(page, bool) or page < 1:
                raise LibraryError("page_not_found", 400)
        else:
            page, quote = None, ""
        rects = clean_rects(payload.get("rects", [])) if document_id is not None else []
        shape = None
        if figure is not None:
            rects, shape, quote = [figure["rect"]], figure.get("shape"), figure.get("caption", "")
        deck_id = payload.get("deck_id")
        title = payload.get("deck_title")
        if deck_id is None:
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
                raise LibraryError("title_invalid", 400, "Use a title of 1 to 120 characters.")
        else:
            self.deck(str(deck_id))
        card_id = secrets.token_hex(10)
        stamp = now()
        with self._db.transaction() as conn:
            document_title = None
            if document_id is not None:
                row = conn.execute("SELECT title, page_count FROM documents WHERE id = ?", (document_id,)).fetchone()
                if row is None:
                    raise LibraryError("document_not_found", 404)
                if row["page_count"] and page > row["page_count"]:
                    raise LibraryError("page_not_found", 400)
                document_title = row["title"]
            if deck_id is None:
                deck_id = secrets.token_hex(10)
                conn.execute("INSERT INTO decks(id, title, document_ids, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                             (deck_id, " ".join(title.split()), dumps([document_id] if document_id else []), stamp, stamp))
            count, last = conn.execute("SELECT COUNT(*), COALESCE(MAX(ordinal), -1) FROM cards WHERE deck_id = ?",
                                       (deck_id,)).fetchone()
            if count >= MAX_DECK_CARDS:
                raise LibraryError("deck_full", 409, f"A deck holds up to {MAX_DECK_CARDS} cards. Start another deck.")
            conn.execute(
                "INSERT INTO cards(id, deck_id, ordinal, front, back, document_id, document_title, page, quote, rects, "
                "box, due_at, reviews, lapses, created_at, visual, shape) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 0, ?, ?, ?)",
                (card_id, deck_id, last + 1, front.strip(), back.strip(), document_id, document_title, page,
                 " ".join(quote.split()), dumps(rects), stamp, stamp, int(visual), dumps(shape) if shape else None))
            conn.execute("UPDATE decks SET updated_at = ? WHERE id = ?", (stamp, deck_id))
        return {"deck_id": deck_id, "card": self._card(self._card_row(deck_id, card_id))}

    def rename_deck(self, deck_id: str, title: object) -> dict[str, Any]:
        self.deck(deck_id)
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            raise LibraryError("title_invalid", 400, "Use a title of 1 to 120 characters.")
        with self._db.transaction() as conn:
            conn.execute("UPDATE decks SET title = ?, updated_at = ? WHERE id = ?", (" ".join(title.split()), now(), deck_id))
        return self.deck(deck_id)

    def delete_deck(self, deck_id: str) -> None:
        self.deck(deck_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM decks WHERE id = ?", (deck_id,))

    def _card_row(self, deck_id: str, card_id: str) -> Any:
        if not valid_id(deck_id) or not valid_id(card_id):
            raise LibraryError("card_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM cards WHERE id = ? AND deck_id = ?", (card_id, deck_id)).fetchone()
        if row is None:
            raise LibraryError("card_not_found", 404)
        return row

    def edit_card(self, deck_id: str, card_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        row = self._card_row(deck_id, card_id)
        if set(changes) - {"front", "back"}:
            raise LibraryError("card_field_invalid", 400)
        front = changes.get("front", row["front"])
        back = changes.get("back", row["back"])
        if not all(isinstance(v, str) and v.strip() and len(v) <= 1000 for v in (front, back)):
            raise LibraryError("card_invalid", 400, "A card needs a question and an answer of up to 1,000 characters.")
        with self._db.transaction() as conn:
            conn.execute("UPDATE cards SET front = ?, back = ? WHERE id = ?", (front.strip(), back.strip(), card_id))
            conn.execute("UPDATE decks SET updated_at = ? WHERE id = ?", (now(), deck_id))
        return self._card(self._card_row(deck_id, card_id))

    def delete_card(self, deck_id: str, card_id: str) -> None:
        self._card_row(deck_id, card_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM cards WHERE id = ?", (card_id,))

    def review(self, deck_id: str, card_id: str, grade: object, at: float | None = None) -> dict[str, Any]:
        """Schedule a card after a review (Leitner boxes)."""
        row = self._card_row(deck_id, card_id)
        if grade not in {"again", "hard", "good", "easy"}:
            raise LibraryError("grade_invalid", 400)
        stamp = now() if at is None else at
        box = int(row["box"])
        lapses = int(row["lapses"])
        if grade == "again":
            box, lapses, wait = 1, lapses + 1, 600.0
        elif grade == "hard":
            box = max(1, box)
            wait = max(600.0, INTERVALS[box] * 86400 / 2)
        else:
            box = min(len(INTERVALS) - 1, box + (1 if grade == "good" else 2))
            wait = INTERVALS[box] * 86400
        with self._db.transaction() as conn:
            conn.execute("UPDATE cards SET box = ?, due_at = ?, reviews = reviews + 1, lapses = ?, reviewed_at = ? WHERE id = ?",
                         (box, stamp + wait, lapses, stamp, card_id))
            conn.execute("UPDATE decks SET updated_at = ? WHERE id = ?", (stamp, deck_id))
            conn.execute("INSERT INTO reviews(deck_id, card_id, grade, box_before, box_after, at) VALUES (?, ?, ?, ?, ?, ?)",
                         (deck_id, card_id, grade, int(row["box"]), box, stamp))
        return self._card(self._card_row(deck_id, card_id))

    def activity(self, days: int = 84, at: float | None = None, utc_offset_minutes: int = 0) -> dict[str, Any]:
        """What actually happened and what is coming: reviews per day, and cards due per day ahead.

        Days are counted in the browser's time zone (``utc_offset_minutes``, as JavaScript's
        ``-getTimezoneOffset()``), so "today" matches the user's calendar.
        """
        stamp = now() if at is None else at
        shift = max(-14 * 60, min(14 * 60, int(utc_offset_minutes))) * 60
        today = math.floor((stamp + shift) / 86400)
        start = (today - days + 1) * 86400 - shift
        with self._db.connect() as conn:
            rows = conn.execute("SELECT at, grade FROM reviews WHERE at >= ?", (start,)).fetchall()
            ahead = conn.execute("SELECT due_at FROM cards WHERE due_at < ?", ((today + 8) * 86400 - shift,)).fetchall()
            totals = conn.execute("SELECT COUNT(*) AS cards, SUM(CASE WHEN box >= 4 THEN 1 ELSE 0 END) AS settled, "
                                  "SUM(CASE WHEN reviews = 0 THEN 1 ELSE 0 END) AS new FROM cards").fetchone()
            first = conn.execute("SELECT MIN(at) FROM reviews").fetchone()[0]
        per_day = [0] * days
        known = 0
        for row in rows:
            index = math.floor((row["at"] + shift) / 86400) - (today - days + 1)
            if 0 <= index < days:
                per_day[index] += 1
            if row["grade"] in {"good", "easy"}:
                known += 1
        forecast = [0] * 8  # today (including overdue), then the next seven days
        for row in ahead:
            index = max(0, math.floor((row["due_at"] + shift) / 86400) - today)
            if index < 8:
                forecast[index] += 1
        streak = 0
        for count in reversed(per_day[:-1] if per_day[-1] == 0 else per_day):
            if not count:
                break
            streak += 1
        return {"days": per_day, "forecast": forecast, "reviewed_today": per_day[-1], "streak": streak,
                "recall": round(known / len(rows), 3) if rows else None, "reviews": len(rows),
                "cards": int(totals["cards"] or 0), "settled": int(totals["settled"] or 0), "new": int(totals["new"] or 0),
                "since": first}

    def due_count(self) -> int:
        with self._db.connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM cards WHERE due_at <= ?", (now(),)).fetchone()[0])

    def _note_passages(self, note_ids: list[str]) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in note_ids)
        with self._db.connect() as conn:
            rows = conn.execute(f"SELECT * FROM notes WHERE id IN ({placeholders}) AND document_id IS NOT NULL AND quote != '' AND visual = 0",
                                note_ids).fetchall()
        return [{"chunk_id": None, "document_id": row["document_id"], "document_title": row["document_title"] or "",
                 "page": row["page"], "text": row["quote"], "rects": loads(row["rects"], [])}
                for row in rows if len(row["quote"].split()) >= 8]

    async def create_deck(self, document_ids: object, note_ids: object = None, title: object = None,
                          count: object = 12) -> AsyncIterator[dict[str, Any]]:
        if not isinstance(document_ids, list) or not all(valid_document_id(v) for v in document_ids) or len(document_ids) > 10:
            raise StudioError("documents_invalid", 400, "Choose up to 10 documents.")
        if note_ids is not None and (not isinstance(note_ids, list) or not all(isinstance(v, str) and _ID.fullmatch(v) for v in note_ids)):
            raise StudioError("notes_invalid", 400)
        if not isinstance(count, int) or isinstance(count, bool) or not 4 <= count <= MAX_CARDS:
            raise StudioError("count_invalid", 400, f"Ask for 4 to {MAX_CARDS} cards.")
        document_ids = list(dict.fromkeys(document_ids))
        note_ids = list(dict.fromkeys(note_ids or []))
        if not document_ids and not note_ids:
            raise StudioError("documents_invalid", 400, "Choose a document or some notes.")
        documents = [await run_in_threadpool(self._document, document_id) for document_id in document_ids]
        for document in documents:
            self._require_ready(document)
        model, _ = await self._chat.chat_model()
        settings = await run_in_threadpool(self._settings.get)
        # Batches of five passages, one card per passage.
        batches: list[list[dict[str, Any]]] = []
        if note_ids:
            notes = await run_in_threadpool(self._note_passages, note_ids)
            if not notes:
                raise StudioError("notes_too_short", 409, "The chosen notes are too short to make cards from.")
            batches += [notes[i:i + 5] for i in range(0, min(len(notes), count), 5)]
        remaining = max(0, count - sum(len(batch) for batch in batches))
        if documents and remaining:
            share = math.ceil(remaining / len(documents))
            for document in documents:
                passages = await run_in_threadpool(self.sample, document, share, 10**9)
                batches += [passages[i:i + 5] for i in range(0, len(passages), 5)]
        names = [document["title"] for document in documents]
        clean_title = " ".join(title.split())[:120] if isinstance(title, str) and title.strip() else (
            names[0] if len(names) == 1 else f"{len(names)} documents" if names else "From my notes")
        deck_id = secrets.token_hex(10)
        stamp = now()

        def create() -> None:
            with self._db.transaction() as conn:
                conn.execute("INSERT INTO decks(id, title, document_ids, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                             (deck_id, clean_title, dumps(document_ids), stamp, stamp))

        await run_in_threadpool(create)
        yield {"type": "created", "deck_id": deck_id, "steps": len(batches)}
        schema = {"type": "object", "properties": {"cards": {"type": "array", "items": {"type": "object", "properties": {
            "question": {"type": "string"}, "answer": {"type": "string"}, "excerpt": {"type": "integer"}},
            "required": ["question", "answer", "excerpt"]}}}, "required": ["cards"]}
        system = ("You write study flashcards from numbered excerpts. Each card tests one fact stated in one excerpt. "
                  "The question must make sense on its own, and the answer is short and taken from that excerpt.")
        made = 0
        fronts: set[str] = set()
        rejected = 0
        try:
            async for event in self._write_cards(deck_id, batches, count, model, settings, schema, system, fronts):
                if event["type"] == "progress":
                    made = event["cards"]
                    rejected = event["rejected"]
                yield {key: value for key, value in event.items() if key != "rejected"}
        finally:
            if made == 0:
                # Stopped, failed or nothing passed the check: an empty deck is not kept.
                # Synchronous on purpose: nothing may be awaited while the request is closing.
                self._drop_if_empty(deck_id)
        if made == 0:
            raise OllamaError("no_cards", "No flashcards could be checked against the document. Try again or choose other passages.")
        yield {"type": "done", "deck": await run_in_threadpool(self.deck, deck_id), "rejected": rejected}

    def _drop_if_empty(self, deck_id: str) -> None:
        with self._db.transaction() as conn:
            if conn.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ?", (deck_id,)).fetchone()[0] == 0:
                conn.execute("DELETE FROM decks WHERE id = ?", (deck_id,))

    async def _write_cards(self, deck_id: str, batches: list[list[dict[str, Any]]], count: int, model: str, settings: Any,
                           schema: dict[str, Any], system: str, fronts: set[str]) -> AsyncIterator[dict[str, Any]]:
        made = 0
        rejected = 0
        for step, batch in enumerate(batches, start=1):
            if made >= count:
                break
            prompt = f"Excerpts:\n{_excerpts(batch)}\n\nWrite {len(batch)} flashcards, one per excerpt."
            reply = await self._chat.complete_json(model, [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                                   schema, settings=settings, max_tokens=900)
            try:
                cards = _parse(reply).get("cards", [])
            except OllamaError:
                cards = []
            rows = []
            for card in cards if isinstance(cards, list) else []:
                if not isinstance(card, dict):
                    continue
                front = " ".join(str(card.get("question", "")).split())
                back = " ".join(str(card.get("answer", "")).split())
                excerpt = card.get("excerpt")
                if not (isinstance(excerpt, int) and 1 <= excerpt <= len(batch)) or not 8 <= len(front) <= 300 or not 1 <= len(back) <= 300:
                    rejected += 1
                    continue
                passage = batch[excerpt - 1]
                if front.casefold() in fronts or support(back, passage["text"]) < 0.6:
                    rejected += 1
                    continue  # unsupported by its passage, or a repeat
                fronts.add(front.casefold())
                rows.append((secrets.token_hex(10), deck_id, made + len(rows), front, back, passage["document_id"],
                             passage["document_title"], passage["page"], passage["text"], dumps(passage["rects"]), now(), now()))
                if made + len(rows) >= count:
                    break

            def insert(rows: list[tuple[Any, ...]] = rows) -> None:
                with self._db.transaction() as conn:
                    if conn.execute("SELECT 1 FROM decks WHERE id = ?", (deck_id,)).fetchone() is None:
                        return
                    conn.executemany(
                        "INSERT INTO cards(id, deck_id, ordinal, front, back, document_id, document_title, page, quote, rects, "
                        "due_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
                    conn.execute("UPDATE decks SET updated_at = ? WHERE id = ?", (now(), deck_id))

            await run_in_threadpool(insert)
            made += len(rows)
            yield {"type": "progress", "step": step, "steps": len(batches), "cards": made, "rejected": rejected}

    # -- comparisons ----------------------------------------------------
    @staticmethod
    def _clean_fields(fields: object) -> list[str]:
        if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_FIELDS:
            raise StudioError("fields_invalid", 400, f"Add 1 to {MAX_FIELDS} fields.")
        clean: list[str] = []
        for field in fields:
            if not isinstance(field, str) or not field.strip() or len(field.strip()) > 80:
                raise StudioError("fields_invalid", 400, "Each field is a short description of up to 80 characters.")
            value = " ".join(field.split())
            if value.casefold() not in {item.casefold() for item in clean}:
                clean.append(value)
        return clean

    def comparisons(self) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM comparisons ORDER BY updated_at DESC").fetchall()
        return [{"id": row["id"], "title": row["title"], "document_ids": loads(row["document_ids"], []),
                 "fields": loads(row["fields"], []), "created_at": row["created_at"], "updated_at": row["updated_at"]}
                for row in rows]

    def comparison(self, comparison_id: str) -> dict[str, Any]:
        if not valid_id(comparison_id):
            raise LibraryError("comparison_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM comparisons WHERE id = ?", (comparison_id,)).fetchone()
            if row is None:
                raise LibraryError("comparison_not_found", 404)
            cells = conn.execute("SELECT * FROM comparison_cells WHERE comparison_id = ?", (comparison_id,)).fetchall()
            ids = loads(row["document_ids"], [])
            placeholders = ",".join("?" for _ in ids) or "''"
            docs = {r["id"]: public_document(r) for r in conn.execute(
                f"SELECT {DOCUMENT_COLUMNS} FROM documents d WHERE d.id IN ({placeholders})", ids)}
        fields = loads(row["fields"], [])
        return {
            "id": row["id"], "title": row["title"], "fields": fields, "created_at": row["created_at"], "updated_at": row["updated_at"],
            "documents": [docs.get(document_id) or {"id": document_id, "title": "Removed document", "status": "missing"}
                          for document_id in ids],
            "cells": [self._cell(cell) for cell in cells if cell["field"] in fields and cell["document_id"] in ids],
            "job": self.jobs.get(comparison_id),
        }

    @staticmethod
    def _cell(row: Any) -> dict[str, Any]:
        legacy = row["status"] == "found" and bool(row["verified"]) and row["reason"] != "manual"
        cell = {"document_id": row["document_id"], "field": row["field"], "status": row["status"], "value": row["value"],
                "verified": False, "page": row["page"], "quote": row["quote"], "rects": loads(row["rects"], []),
                "model": row["model"], "reason": "legacy_review" if legacy else row["reason"], "searched": row["searched"], "total": row["total"],
                "alternatives": loads(row["alternatives"], [])}
        if (cell["status"] == "found" and cell["reason"] != "manual" and verification.asks_power_source(cell["field"])
                and (cell["reason"] != "extracted" or not verification.states_power_source(cell["value"], cell["quote"]))):
            cell.update(status="not_found", value="", reason="not_stated", page=None, quote="", rects=[], alternatives=[])
        return cell

    def create_comparison(self, document_ids: object, fields: object, title: object = None) -> dict[str, Any]:
        if not isinstance(document_ids, list) or not 1 <= len(document_ids) <= MAX_COMPARE_DOCUMENTS \
                or not all(valid_document_id(v) for v in document_ids):
            raise StudioError("documents_invalid", 400, f"Choose 1 to {MAX_COMPARE_DOCUMENTS} documents.")
        ids = list(dict.fromkeys(document_ids))
        clean_fields = self._clean_fields(fields)
        for document_id in ids:
            self._document(document_id)
        comparison_id = secrets.token_hex(10)
        stamp = now()
        clean_title = " ".join(title.split())[:120] if isinstance(title, str) and title.strip() else "Comparison"
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO comparisons(id, title, document_ids, fields, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (comparison_id, clean_title, dumps(ids), dumps(clean_fields), stamp, stamp))
        return self.comparison(comparison_id)

    def update_comparison(self, comparison_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        current = self.comparison(comparison_id)
        if set(changes) - {"title", "fields", "document_ids"}:
            raise StudioError("comparison_field_invalid", 400)
        title = changes.get("title", current["title"])
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            raise LibraryError("title_invalid", 400, "Use a title of 1 to 120 characters.")
        fields = self._clean_fields(changes["fields"]) if "fields" in changes else current["fields"]
        ids = current_ids = [doc["id"] for doc in current["documents"]]
        if "document_ids" in changes:
            raw = changes["document_ids"]
            if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_COMPARE_DOCUMENTS or not all(valid_document_id(v) for v in raw):
                raise StudioError("documents_invalid", 400, f"Choose 1 to {MAX_COMPARE_DOCUMENTS} documents.")
            ids = list(dict.fromkeys(raw))
            for document_id in set(ids) - set(current_ids):
                self._document(document_id)
        with self._db.transaction() as conn:
            conn.execute("UPDATE comparisons SET title = ?, fields = ?, document_ids = ?, updated_at = ? WHERE id = ?",
                         (" ".join(title.split()), dumps(fields), dumps(ids), now(), comparison_id))
        return self.comparison(comparison_id)

    def delete_comparison(self, comparison_id: str) -> None:
        self.comparison(comparison_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM comparisons WHERE id = ?", (comparison_id,))

    # -- filling ----------------------------------------------------------
    def cells_to_fill(self, comparison_id: str, refresh: bool = False, only: dict[str, Any] | None = None,
                      replace_edited: bool = False) -> list[tuple[str, str, str]]:
        """What a run would do, as (document_id, field, revision) in table order. A cell asked for by name
        is looked up again even though it is filled; otherwise only empty and failed cells are (all with
        ``refresh``). A cell the reader edited is included only with ``replace_edited``.

        Which cells to fill, and the revision each had, are read from one snapshot, so an edit made after
        the decision always counts as newer than the work."""
        table = self.comparison(comparison_id)
        with self._db.connect() as conn:
            rows = {(row["document_id"], row["field"]): row for row in conn.execute(
                "SELECT * FROM comparison_cells WHERE comparison_id = ?", (comparison_id,))}
        chosen: list[tuple[str, str, str]] = []
        for field in table["fields"]:
            for doc in table["documents"]:
                row = rows.get((doc["id"], field))
                edited = row is not None and row["reason"] == "manual"
                if only is not None:
                    if only.get("document_id") != doc["id"] or only.get("field") != field:
                        continue
                    if edited and not replace_edited:
                        raise StudioError("cell_edited", 409, "You edited this cell. Looking it up again would replace your value.")
                elif edited:
                    if not (refresh and replace_edited):
                        continue
                elif row is not None and not refresh and row["status"] != "failed":
                    continue
                chosen.append((doc["id"], field, self.revision(row)))
        return chosen

    @staticmethod
    def stored_cell(conn: Any, comparison_id: str, document_id: str, field: str) -> Any:
        return conn.execute("SELECT * FROM comparison_cells WHERE comparison_id = ? AND document_id = ? AND field = ?",
                            (comparison_id, document_id, field)).fetchone()

    @staticmethod
    def revision(row: Any) -> str:
        """What identifies a stored cell as it is now; empty for a cell that has never been written."""
        if row is None:
            return ""
        state = [row["created_at"], row["status"], row["value"], row["reason"], row["verified"], row["page"]]
        return hashlib.sha256(dumps(state).encode("utf-8")).hexdigest()[:20]

    def public_cell(self, row: Any) -> dict[str, Any]:
        return self._cell(row)

    async def require_models(self) -> None:
        await self._chat.chat_model()

    async def fill_cell(self, comparison_id: str, document_id: str, field: str, thorough: bool = False) -> dict[str, Any] | None:
        """Read one cell; None if the table no longer has that row or column. The job stores the result,
        and only if the cell has not changed since the work was accepted."""
        table = await run_in_threadpool(self.comparison, comparison_id)
        doc = next((item for item in table["documents"] if item["id"] == document_id), None)
        if doc is None or field not in table["fields"]:
            return None
        model, installed = await self._chat.chat_model()
        settings = await run_in_threadpool(self._settings.get)
        searchers = [] if settings.keyword_only else await run_in_threadpool(self._retriever.models)
        embedder = "" if settings.keyword_only else await run_in_threadpool(active_model, self._db, searchers, settings.embedding_model)
        cell: dict[str, Any] = {"document_id": document_id, "field": field, "status": "failed", "value": "", "verified": False,
                                "page": None, "quote": "", "rects": [], "model": model, "reason": None}
        if doc.get("status") == "missing":
            cell.update(value="This document was removed.", reason="removed")
        elif doc.get("status") != "ready" or not doc.get("chunk_count") or (not settings.keyword_only and (not embedder or doc.get("embedding_model") != embedder)):
            cell.update(value="This document cannot be searched yet.", reason="not_searchable")
        else:
            try:
                cell.update(await self._extract(doc, field, model, embedder, settings, thorough))
            except OllamaError as exc:
                if exc.code in _STOPPING:
                    raise
                cell.update(value=exc.message or "The model failed on this cell.", reason="model_error")
        if cell["verified"]:
            # Candidate ranking may use model or lexical checks. It cannot certify the result.
            cell.update(verified=False, reason="extracted")
        return cell

    async def run_comparison(self, comparison_id: str, refresh: bool = False, only: dict[str, Any] | None = None,
                             thorough: bool = False, replace_edited: bool = False) -> AsyncIterator[dict[str, Any]]:
        """Start (or join) the table's job and report its progress. Closing this stream changes nothing:
        the job belongs to the application."""
        job = await self.jobs.start(comparison_id, refresh, only, thorough, replace_edited)
        async for event in self.jobs.follow(comparison_id, job):
            yield event

    async def _extract(self, doc: dict[str, Any], field: str, model: str, embedder: str, settings: Any,
                       thorough: bool = False) -> dict[str, Any]:
        """One cell: see :mod:`extraction` for the strategy and the measurements behind it."""
        total = int(doc.get("chunk_count") or 0)
        if extraction.is_picture_field(field):
            return {"status": "not_found", "value": "", "reason": "pictures", "searched": 0, "total": total}
        limit = extraction.MAX_THOROUGH if thorough else extraction.FIRST_PASS
        passages = await run_in_threadpool(self._ranked_passages, doc, field, embedder, limit)
        if not passages:
            return {"status": "not_found", "value": "", "reason": "no_passages", "searched": 0, "total": total}
        read: set[int] = set()
        audited: dict[tuple[str, str], str] = {}
        review: list[dict[str, Any]] = []

        async def ask(window: list[dict[str, Any]], think: bool) -> dict[str, Any]:
            read.update(item["id"] for item in window)
            # Restating the field after the excerpts was measured best with gemma4:e2b
            # (docs/product/EXPANSION-LEDGER.md, "Extraction prompt").
            prompt = (f"Document: “{doc['title']}”\nField: {field}\n\nExcerpts:\n{_excerpts(window)}\n\n"
                      f"Field to extract: {field}")
            system = EXTRACT_SYSTEM + (extraction.LIST_NOTE if extraction.is_list_field(field) else "")
            reply = await self._chat.complete_json(model, [{"role": "system", "content": system},
                                                           {"role": "user", "content": prompt}],
                                                   EXTRACT_SCHEMA, settings=settings, max_tokens=400, think=think)
            try:
                data = _parse(reply)
            except OllamaError:
                return {"status": "failed", "value": "The model's reply could not be read.", "reason": "unreadable_reply"}
            cell = judge_extraction(field, data, window)
            if (cell["status"] == "found" and extraction.is_measure_field(field)
                    and extraction.numbers(cell["value"]) - extraction.numbers(cell.get("quote", ""))):
                return {"status": "not_found", "value": "", "reason": "not_stated"}
            if cell["status"] == "found" and extraction.has_role_rule(field):
                value, stating = extraction.stated_in_role(field, cell["value"], window)
                if stating is None:
                    return {"status": "not_found", "value": "", "reason": "not_stated"}
                cell = {**cell, "value": value, "verified": True, "reason": None, "page": stating["page"], "quote": stating["text"],
                        "rects": stating["rects"]}
            elif cell["status"] == "found" and cell.get("quote") and cell.get("reason") != "unsupported":
                cell = await confirm(cell)
            if (cell["status"] == "found" and verification.asks_power_source(field)
                    and (not cell.get("verified") or not verification.states_power_source(cell["value"], cell["quote"]))):
                return {"status": "not_found", "value": "", "reason": "not_stated"}
            if cell["status"] == "found" and cell.get("verified") and extraction.repeats_title(field, cell["value"], doc["title"]):
                cell = {**cell, "verified": False, "reason": "title_only"}
            return cell

        async def confirm(cell: dict[str, Any]) -> dict[str, Any]:
            """Check that the passage states this field about this document, not merely these words."""
            text = verification.prompt(doc["title"], field, cell["value"], cell["quote"])
            key = (cell["value"].casefold(), text)
            if key not in audited:
                audited[key] = await self._audit(field, text, model, settings)
            outcome = audited[key]
            if outcome == "refused":
                return {"status": "not_found", "value": "", "reason": "not_stated"}
            doubt = None if cell["reason"] == "relation_unchecked" else cell["reason"]
            if outcome == "planned":
                doubt = doubt or "only_planned"
            elif outcome == "unclear":
                doubt = doubt or "relation_unconfirmed"
            if doubt is None and extraction.is_measure_field(field) and verification.several_values(cell["value"]):
                doubt = "several_values"
            result = {**cell, "verified": doubt is None, "reason": doubt}
            if doubt in ("only_planned", "relation_unconfirmed") and not verification.asks_power_source(field):
                review.append(result)
            return result

        async def two_at_a_time(first: int, last: int) -> dict[str, Any] | None:
            for start in range(first, min(last, len(passages)), extraction.WINDOW):
                cell = await ask(passages[start:start + extraction.WINDOW], False)
                if cell["status"] == "found" and cell.get("verified"):
                    return cell
            return None

        cell = await two_at_a_time(0, extraction.FIRST_PASS)
        if cell is None:
            second = await ask(passages[:extraction.THINKING_PASS], True)
            if thorough and not (second["status"] == "found" and second.get("verified")):
                cell = await two_at_a_time(extraction.FIRST_PASS, len(passages))
            cell = cell or second
        if cell["status"] == "found" and cell.get("verified") and extraction.is_measure_field(field) and extraction.numbers(cell["value"]):
            cell = {**cell, "alternatives": await self._other_values(doc, field, cell["value"], passages[:extraction.THINKING_PASS],
                                                                     model, settings)}
            read.update(item["id"] for item in passages[:extraction.THINKING_PASS])
        if cell["status"] == "not_found" and review:
            cell = review[0]  # something is stated, but not clearly enough to confirm: shown for the reader to judge
        if cell["status"] == "not_found" and extraction.is_author_field(field):
            cell = await run_in_threadpool(self._file_author, doc) or cell
        return {**cell, "searched": min(len(read), total or len(read)), "total": total}

    def _ranked_passages(self, doc: dict[str, Any], field: str, embedder: str, limit: int) -> list[dict[str, Any]]:
        """The document's passages for a field, best first; with a large limit, every passage up to it."""
        hits = self._retriever.search(_field_queries(field), [doc], embedder, min(limit, 80), False)
        passages = [{"id": hit.chunk_id, "page": hit.page, "text": hit.text, "rects": hit.rects} for hit in hits]
        if len(passages) < limit:
            seen = {item["id"] for item in passages}
            with self._db.connect() as conn:
                rows = conn.execute("SELECT id, page, text, rects FROM chunks WHERE document_id = ? ORDER BY ordinal",
                                    (doc["id"],)).fetchall() if limit > extraction.FIRST_PASS else []
            passages += [{"id": row["id"], "page": row["page"], "text": row["text"], "rects": loads(row["rects"], [])}
                         for row in rows if row["id"] not in seen]
        return passages[:limit]

    async def _audit(self, field: str, text: str, model: str, settings: Any) -> str:
        try:
            reply = await self._chat.complete_json(model, [{"role": "system", "content": verification.SYSTEM},
                                                           {"role": "user", "content": text}],
                                                   verification.SCHEMA, settings=settings, max_tokens=400, think=True, temperature=0.0)
            return verification.verdict(field, _parse(reply))
        except OllamaError as exc:
            if exc.code in _STOPPING:
                raise
            return "unclear"

    async def _other_values(self, doc: dict[str, Any], field: str, value: str, passages: list[dict[str, Any]], model: str,
                            settings: Any) -> list[dict[str, Any]]:
        prompt = (f"Document: “{doc['title']}”\nField: {field}\nValue already found: {value}\n\nExcerpts:\n{_excerpts(passages)}\n\n"
                  f"Different values stated for exactly: {field}")
        try:
            reply = await self._chat.complete_json(model, [{"role": "system", "content": extraction.OTHER_SYSTEM},
                                                           {"role": "user", "content": prompt}],
                                                   extraction.OTHER_SCHEMA, settings=settings, max_tokens=500, think=True)
            return [other for other in extraction.other_values(_parse(reply), value, passages)
                    if not verification.wrong_units(field, other["value"])]
        except OllamaError as exc:
            if exc.code in _STOPPING:
                raise
            return []  # the value already found stands; the extra check is not repeated

    def _file_author(self, doc: dict[str, Any]) -> dict[str, Any] | None:
        """The author recorded in the PDF file itself, clearly marked: it is not printed on a page
        and is sometimes only whoever exported the file."""
        if self._visuals is None:
            return None
        try:
            author = self._visuals.metadata(doc["id"]).get("author", "")
        except LibraryError:
            return None
        if not author:
            return None
        return {"status": "found", "value": author, "verified": False, "reason": "file_details", "page": None, "quote": "", "rects": []}

    def write_cell(self, conn: Any, comparison_id: str, cell: dict[str, Any]) -> None:
        """Write one cell inside the caller's transaction."""
        if conn.execute("SELECT 1 FROM comparisons WHERE id = ?", (comparison_id,)).fetchone() is None:
            return
        conn.execute(
            "INSERT INTO comparison_cells(comparison_id, document_id, field, status, value, verified, page, quote, "
            "rects, model, reason, created_at, searched, total, alternatives) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(comparison_id, document_id, field) DO UPDATE SET status=excluded.status, value=excluded.value, "
            "verified=excluded.verified, page=excluded.page, quote=excluded.quote, rects=excluded.rects, "
            "model=excluded.model, reason=excluded.reason, created_at=excluded.created_at, searched=excluded.searched, "
            "total=excluded.total, alternatives=excluded.alternatives",
            (comparison_id, cell["document_id"], cell["field"], cell["status"], cell["value"], int(cell["verified"]),
             cell["page"], cell["quote"], dumps(cell["rects"]), cell["model"], cell.get("reason"), now(),
             cell.get("searched"), cell.get("total"), dumps(cell.get("alternatives") or [])))
        conn.execute("UPDATE comparisons SET updated_at = ? WHERE id = ?", (now(), comparison_id))

    def set_cell(self, comparison_id: str, document_id: object, field: object, value: object) -> dict[str, Any]:
        """The user's own value for a cell. Evidence already found stays attached; the cell is marked as edited."""
        table = self.comparison(comparison_id)
        if not isinstance(field, str) or field not in table["fields"]:
            raise StudioError("field_invalid", 400, "This table has no such field.")
        if not isinstance(document_id, str) or document_id not in {doc["id"] for doc in table["documents"]}:
            raise StudioError("documents_invalid", 400, "This table has no such document.")
        if not isinstance(value, str) or len(value) > 600:
            raise StudioError("value_invalid", 400, "A value is up to 600 characters.")
        text = " ".join(value.split())
        # The evidence kept with the value is read in the same transaction that writes it.
        with self._db.transaction() as conn:
            row = self.stored_cell(conn, comparison_id, document_id, field)
            evidence = self._cell(row) if row is not None and row["status"] == "found" else None
            cell = {"searched": None, "total": None, "alternatives": [],
                    "document_id": document_id, "field": field, "status": "found" if text else "not_found", "value": text,
                    "verified": False, "page": evidence["page"] if evidence else None, "quote": evidence["quote"] if evidence else "",
                    "rects": evidence["rects"] if evidence else [], "model": None, "reason": "manual"}
            self.write_cell(conn, comparison_id, cell)
        return self.comparison(comparison_id)

    def export_comparison(self, comparison_id: str, kind: str) -> tuple[str, str, str]:
        table = self.comparison(comparison_id)
        cells = {(cell["document_id"], cell["field"]): cell for cell in table["cells"]}

        def text(doc_id: str, field: str) -> str:
            cell = cells.get((doc_id, field))
            if cell is None:
                return ""
            if cell["status"] == "found":
                if cell.get("reason") == "unsupported":
                    return f"Unsupported: {cell['value']}"
                notes = [f"p. {cell['page']}"] if cell["page"] else []
                if cell.get("reason") in ("number_mismatch", "not_a_date", "not_a_quantity", "title_only", "only_planned",
                                          "relation_unconfirmed", "several_values"):
                    notes.append("check")
                if cell.get("reason") in ("extracted", "legacy_review"):
                    notes.append("extracted; review source" if cell["reason"] == "extracted" else "legacy extraction; review source")
                if cell.get("reason") == "file_details":
                    notes.append("from the PDF file details")
                notes += [f"also stated: {other['value']}, p. {other['page']}" for other in cell.get("alternatives") or []]
                if cell.get("reason") == "partial":
                    notes.append("unconfirmed")
                if cell.get("reason") == "manual":
                    notes.append("edited")
                return cell["value"] + (f" ({', '.join(notes)})" if notes else "")
            if cell["status"] == "not_found":
                if cell.get("reason") == "manual":
                    return "Left empty (edited)"
                if cell.get("reason") == "pictures":
                    return "Needs the pictures (not read from text)"
                if cell.get("searched") and cell.get("total") and cell["searched"] < cell["total"]:
                    return f"Not found in {cell['searched']} of {cell['total']} passages searched"
                return "Not found"
            return "Not checked"

        header = ["Field"] + [doc["title"] for doc in table["documents"]]
        rows = [[field] + [text(doc["id"], field) for doc in table["documents"]] for field in table["fields"]]
        if kind == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            # Cells starting with a formula character are quoted so spreadsheets show them as text.
            writer.writerows([[("'" + value) if value[:1] in "=+-@\t\r" else value for value in row] for row in [header] + rows])
            return table["title"], "text/csv; charset=utf-8", "\ufeff" + buffer.getvalue()
        escape = lambda value: value.replace("|", "\\|").replace("\n", " ")  # noqa: E731
        lines = [f"# {table['title']}", "", "| " + " | ".join(escape(v) for v in header) + " |",
                 "|" + "---|" * len(header)]
        lines += ["| " + " | ".join(escape(v) for v in row) + " |" for row in rows]
        return table["title"], "text/markdown; charset=utf-8", "\n".join(lines) + "\n"
