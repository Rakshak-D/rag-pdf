"""Memory: short facts the user chose to have remembered.

Nothing is ever added automatically. Every entry is typed or confirmed by the user, can be edited,
switched off or deleted, and is used only while memory is turned on, and only for answers that are
not grounded in documents (so a memory can never leak into, or be mistaken for, document evidence).
Entries are stored in the application database; they can be read as a MEMORY.md file.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from .db import Database, now
from .library import LibraryError


MAX_ITEMS = 60
MAX_TEXT = 400
#: What can be given to a model with one question.
MAX_PROMPT_CHARS = 2000
_ID = re.compile(r"^[0-9a-f]{20}$")
# Obvious credentials are refused: memory is sent with later questions and kept in a plain database.
_SECRETS = re.compile(
    r"(?i)\b(?:password|passwd|passcode|pin\s*code|secret|api[\s_-]?key|access[\s_-]?token|private[\s_-]?key)\b\s*(?:is|=|:)\s*\S+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{16,}\b|\b(?:\d[ -]?){13,19}\b")


def clean_text(value: object) -> str:
    if not isinstance(value, str):
        raise LibraryError("memory_invalid", 400, "Write what should be remembered.")
    text = " ".join(value.split())
    if not text or len(text) > MAX_TEXT or any(ord(c) < 32 for c in text):
        raise LibraryError("memory_invalid", 400, f"A memory is up to {MAX_TEXT} characters.")
    if _SECRETS.search(text):
        raise LibraryError("memory_sensitive", 400, "This looks like a password, key or card number, so it was not saved.")
    return text


def _public(row: Any) -> dict[str, Any]:
    return {"id": row["id"], "text": row["text"], "enabled": bool(row["enabled"]), "source": row["source"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


class Memory:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list(self) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM memories ORDER BY created_at, rowid").fetchall()
        return [_public(row) for row in rows]

    def _get(self, memory_id: str) -> dict[str, Any]:
        if _ID.fullmatch(memory_id or ""):
            with self._db.connect() as conn:
                row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if row is not None:
                return _public(row)
        raise LibraryError("memory_not_found", 404)

    def add(self, text: object, source: object = None) -> dict[str, Any]:
        clean = clean_text(text)
        origin = source if source in ("chat", "typed") else "typed"
        memory_id, stamp = secrets.token_hex(10), now()
        with self._db.transaction() as conn:
            existing = conn.execute("SELECT id FROM memories WHERE text = ? COLLATE NOCASE", (clean,)).fetchone()
            if existing is not None:
                memory_id = existing["id"]
            else:
                if conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] >= MAX_ITEMS:
                    raise LibraryError("memory_full", 409, f"Memory holds up to {MAX_ITEMS} entries. Delete one first.")
                conn.execute("INSERT INTO memories(id, text, enabled, source, created_at, updated_at) VALUES (?, ?, 1, ?, ?, ?)",
                             (memory_id, clean, origin, stamp, stamp))
        return self._get(memory_id)

    def update(self, memory_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        current = self._get(memory_id)
        if set(changes) - {"text", "enabled"}:
            raise LibraryError("memory_invalid", 400)
        text = clean_text(changes["text"]) if "text" in changes else current["text"]
        enabled = changes.get("enabled", current["enabled"])
        if not isinstance(enabled, bool):
            raise LibraryError("memory_invalid", 400)
        with self._db.transaction() as conn:
            conn.execute("UPDATE memories SET text = ?, enabled = ?, updated_at = ? WHERE id = ?",
                         (text, int(enabled), now(), memory_id))
        return self._get(memory_id)

    def delete(self, memory_id: str) -> None:
        self._get(memory_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self._scrub()

    def clear(self) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM memories")
        self._scrub()

    def _scrub(self) -> None:
        # Deleted text should not linger in the write-ahead log.
        with self._db.connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def for_prompt(self) -> list[str]:
        """The enabled entries that fit the limit, newest first choice, in the order they were saved."""
        entries = [item for item in self.list() if item["enabled"]]
        chosen: list[str] = []
        used = 0
        for item in reversed(entries):
            if used + len(item["text"]) > MAX_PROMPT_CHARS:
                continue
            chosen.append(item["text"])
            used += len(item["text"])
        return list(reversed(chosen))

    def export_markdown(self) -> str:
        lines = ["# MEMORY", "", "What RAG-PDF was asked to remember. Entries marked (off) are not used.", ""]
        lines += [f"- {item['text']}" + ("" if item["enabled"] else " (off)") for item in self.list()]
        return "\n".join(lines).strip() + "\n"
