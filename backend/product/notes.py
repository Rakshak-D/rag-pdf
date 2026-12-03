"""The notebook: highlights, saved passages, saved answers and free notes.

A note may point at a place in a document (page and PDF-space rectangles), so
the reader can draw it and the notebook can open it. The document's title is
kept with the note, so removing a document leaves its notes readable; they
just can no longer open the page.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from .chat import ChatError, clean_rects, valid_conversation_id
from .db import Database, dumps, loads, now
from .library import LibraryError, valid_document_id


KINDS = ("highlight", "passage", "answer", "note", "figure")
COLORS = ("yellow", "green", "blue", "pink")
MAX_QUOTE = 4000
MAX_BODY = 20000
_ID = re.compile(r"^[0-9a-f]{20}$")


def valid_note_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _public(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        # A saved figure is stored as a highlight of a region (``visual``) and reported as its own kind.
        "kind": "figure" if row["visual"] else row["kind"],
        "has_image": bool(row["visual"]),
        "document_id": row["document_id"],
        "document_title": row["document_title"],
        "page": row["page"],
        "rects": loads(row["rects"], []),
        **({"shape": loads(row["shape"], None)} if row["shape"] else {}),
        "quote": row["quote"],
        "body": row["body"],
        "color": row["color"],
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "sources": loads(row["sources"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _clean_sources(value: object) -> list[dict[str, Any]]:
    """Keep the cited passages of a saved answer, so its citations still open."""
    if not isinstance(value, list):
        return []
    sources = []
    for item in value[:24]:
        if not isinstance(item, dict) or not valid_document_id(item.get("document_id")):
            continue
        n, page = item.get("n"), item.get("page")
        if not isinstance(n, int) or not isinstance(page, int) or isinstance(n, bool) or isinstance(page, bool):
            continue
        sources.append({
            **({"kind": "figure"} if item.get("kind") == "figure" else {}),
            "n": n, "document_id": item["document_id"], "document_title": str(item.get("document_title", ""))[:200],
            "page": page, "text": str(item.get("text", ""))[:MAX_QUOTE], "rects": clean_rects(item.get("rects", [])),
            "cited": bool(item.get("cited", True)),
        })
    return sources


class NotesStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list(self, document_id: str | None = None, kind: str | None = None, query: str | None = None,
             limit: int = 1000) -> list[dict[str, Any]]:
        clauses, params = [], []
        if document_id is not None:
            if not valid_document_id(document_id):
                raise LibraryError("document_not_found", 404)
            clauses.append("document_id = ?")
            params.append(document_id)
        if kind is not None:
            if kind not in KINDS:
                raise LibraryError("note_kind_invalid", 400)
            if kind == "figure":
                clauses.append("visual = 1")
            else:
                clauses.append("kind = ? AND visual = 0")
                params.append(kind)
        if query:
            needle = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")[:200] + "%"
            clauses.append("(quote LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' OR document_title LIKE ? ESCAPE '\\')")
            params += [needle, needle, needle]
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        order = "ORDER BY page, created_at" if document_id is not None else "ORDER BY updated_at DESC"
        with self._db.connect() as conn:
            rows = conn.execute(f"SELECT * FROM notes {where} {order} LIMIT ?", (*params, min(limit, 5000))).fetchall()
        return [_public(row) for row in rows]

    def get(self, note_id: str) -> dict[str, Any]:
        if not valid_note_id(note_id):
            raise LibraryError("note_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise LibraryError("note_not_found", 404)
        return _public(row)

    def image(self, note_id: str) -> bytes:
        self.get(note_id)
        with self._db.connect() as conn:
            row = conn.execute("SELECT image FROM note_images WHERE note_id = ?", (note_id,)).fetchone()
        if row is None:
            raise LibraryError("note_image_missing", 404)
        return bytes(row["image"])

    def create(self, payload: dict[str, Any], figure: dict[str, Any] | None = None) -> dict[str, Any]:
        """Create a note. ``figure`` is the server's own rendering of a saved region
        (never taken from the request): ``rect``, ``caption``, ``thumbnail`` bytes and its size."""
        kind = payload.get("kind")
        if kind not in KINDS:
            raise LibraryError("note_kind_invalid", 400)
        if (kind == "figure") != (figure is not None):
            raise LibraryError("note_kind_invalid", 400)
        if figure is not None:
            payload = {**payload, "quote": figure["caption"], "rects": [figure["rect"]]}
        quote = payload.get("quote", "")
        body = payload.get("body", "")
        color = payload.get("color", "yellow")
        if not isinstance(quote, str) or len(quote) > MAX_QUOTE or not isinstance(body, str) or len(body) > MAX_BODY:
            raise LibraryError("note_too_long", 400, "Notes can hold up to 20,000 characters.")
        if color not in COLORS:
            raise LibraryError("note_color_invalid", 400)
        quote = " ".join(quote.split())
        body = body.strip()
        if kind in {"highlight", "passage"} and not quote:
            raise LibraryError("note_empty", 400, "Select some text first.")
        if kind in {"note", "answer"} and not body:
            raise LibraryError("note_empty", 400, "Write something first.")
        document_id = payload.get("document_id")
        page = payload.get("page")
        title = None
        if document_id is not None:
            if not valid_document_id(document_id):
                raise LibraryError("document_not_found", 404)
            if not isinstance(page, int) or isinstance(page, bool) or page < 1:
                raise LibraryError("page_not_found", 400)
        elif kind in {"highlight", "passage", "figure"}:
            raise LibraryError("document_not_found", 400, "A highlight belongs to a document.")
        else:
            page = None
        conversation_id = payload.get("conversation_id")
        if conversation_id is not None and not valid_conversation_id(conversation_id):
            raise ChatError("conversation_not_found", 404)
        message_id = payload.get("message_id")
        if message_id is not None and not (isinstance(message_id, str) and _ID.fullmatch(message_id)):
            message_id = None
        note_id = secrets.token_hex(10)
        stamp = now()
        with self._db.transaction() as conn:
            if document_id is not None:
                row = conn.execute("SELECT title, page_count FROM documents WHERE id = ?", (document_id,)).fetchone()
                if row is None:
                    raise LibraryError("document_not_found", 404)
                if row["page_count"] and page > row["page_count"]:
                    raise LibraryError("page_not_found", 400)
                title = row["title"]
            if conversation_id is not None and conn.execute(
                    "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
                raise ChatError("conversation_not_found", 404)
            conn.execute(
                "INSERT INTO notes(id, kind, document_id, document_title, page, rects, quote, body, color, conversation_id, "
                "message_id, sources, created_at, updated_at, visual, origin_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (note_id, "highlight" if figure is not None else kind, document_id, title, page,
                 dumps(clean_rects(payload.get("rects", []))), quote, body, color, conversation_id, message_id,
                 dumps(_clean_sources(payload.get("sources", []))), stamp, stamp, int(figure is not None), document_id),
            )
            if figure is not None:
                if figure.get("shape"):
                    conn.execute("UPDATE notes SET shape = ? WHERE id = ?", (dumps(figure["shape"]), note_id))
                conn.execute("INSERT INTO note_images(note_id, image, width, height) VALUES (?, ?, ?, ?)",
                             (note_id, figure["thumbnail"], figure["width"], figure["height"]))
        return self.get(note_id)

    def update(self, note_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        current = self.get(note_id)
        unknown = set(changes) - {"body", "color"}
        if unknown:
            raise LibraryError("note_field_invalid", 400)
        body = changes.get("body", current["body"])
        color = changes.get("color", current["color"])
        if not isinstance(body, str) or len(body) > MAX_BODY:
            raise LibraryError("note_too_long", 400, "Notes can hold up to 20,000 characters.")
        if color not in COLORS:
            raise LibraryError("note_color_invalid", 400)
        if current["kind"] in {"note", "answer"} and not body.strip():
            raise LibraryError("note_empty", 400, "Write something first.")
        with self._db.transaction() as conn:
            conn.execute("UPDATE notes SET body = ?, color = ?, updated_at = ? WHERE id = ?", (body.strip(), color, now(), note_id))
        return self.get(note_id)

    def delete(self, note_id: str) -> None:
        self.get(note_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    def export_markdown(self, document_id: str | None = None) -> tuple[str, str]:
        notes = self.list(document_id=document_id)
        if document_id is not None:
            with self._db.connect() as conn:
                row = conn.execute("SELECT title FROM documents WHERE id = ?", (document_id,)).fetchone()
            title = f"Notes on {row['title']}" if row else "Notes"
        else:
            title = "Notebook"
        lines = [f"# {title}", ""]
        groups: dict[str, list[dict[str, Any]]] = {}
        for note in notes:
            groups.setdefault(note["document_title"] or ("Saved answers" if note["kind"] == "answer" else "Notes"), []).append(note)
        for group, items in groups.items():
            if document_id is None:
                lines += [f"## {group}", ""]
            for note in items:
                where = f" (page {note['page']})" if note["page"] else ""
                if note["kind"] == "figure":
                    lines.append(f"> Figure{where}" + (f": {note['quote']}" if note["quote"] else ""))
                    lines.append("")
                elif note["quote"]:
                    lines.append(f"> {note['quote']}{where}")
                    lines.append("")
                if note["body"]:
                    lines.append(note["body"])
                    lines.append("")
                cited = [source for source in note["sources"] if source.get("cited")]
                if cited:
                    lines.append("Sources:")
                    lines += [f"- [{source['n']}] {source['document_title']}, page {source['page']}" for source in cited]
                    lines.append("")
        if not notes:
            lines.append("_No notes yet._")
        return title, "\n".join(lines).strip() + "\n"
