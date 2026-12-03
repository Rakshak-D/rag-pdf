"""The user's document library: import, inspect, rename, remove.

Files are stored by content hash (``<sha256>.pdf``) inside the library folder,
so user-supplied names never reach the filesystem and re-uploading the same
PDF returns the existing document instead of creating a copy.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool

from .config import AppConfig
from .db import Database, loads, now


_ID = re.compile(r"^[0-9a-f]{24}$")
_STORED = re.compile(r"^[0-9a-f]{64}\.pdf$")
log = logging.getLogger("rag_pdf.library")


class LibraryError(RuntimeError):
    def __init__(self, code: str, status: int = 400, message: str = "") -> None:
        self.code = code
        self.status = status
        self.message = message
        super().__init__(code)


def valid_document_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def display_filename(raw: str | None) -> str:
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if ord(char) >= 32 and ord(char) != 127).strip().strip(".")
    name = " ".join(name.split())[:180]
    if not name:
        name = "Untitled"
    if not name.lower().endswith(".pdf"):
        name = f"{name}.pdf"
    return name


def title_from_filename(name: str) -> str:
    stem = name[:-4] if name.lower().endswith(".pdf") else name
    stem = re.sub(r"[_]+", " ", stem)
    if " " not in stem.strip():
        # A slug such as "mars-science-laboratory": hyphens separate words.
        stem = re.sub(r"(?<=[^\W_])-+(?=[^\W\d_])", " ", stem)
    stem = " ".join(stem.split())
    if stem and stem == stem.lower() and stem[0].isalpha():
        stem = stem[0].upper() + stem[1:]
    return stem[:200] or "Untitled"


def public_document(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "title": row["title"],
        "filename": row["filename"],
        "size_bytes": row["size_bytes"],
        "page_count": row["page_count"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": round(float(row["progress"] or 0), 3),
        "error_code": row["error_code"],
        "warnings": loads(row["warnings"], []),
        "text_page_count": row["text_page_count"],
        "chunk_count": row["chunk_count"],
        "embedding_model": row["embedding_model"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "indexed_at": row["indexed_at"],
        "has_cover": bool(row["has_cover"]) if "has_cover" in keys else False,
        "outline_source": row["outline_source"] if "outline_source" in keys else None,
    }


DOCUMENT_COLUMNS = "d.*, EXISTS(SELECT 1 FROM document_covers c WHERE c.document_id = d.id) AS has_cover"


@dataclass
class ImportResult:
    document: dict[str, Any]
    created: bool


class Library:
    def __init__(self, db: Database, config: AppConfig, on_change: Callable[[], None] | None = None) -> None:
        self._db = db
        self._config = config
        self._on_change = on_change or (lambda: None)

    # -- reading -------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(f"SELECT {DOCUMENT_COLUMNS} FROM documents d ORDER BY d.created_at DESC").fetchall()
        return [public_document(row) for row in rows]

    def get(self, document_id: str) -> dict[str, Any]:
        if not valid_document_id(document_id):
            raise LibraryError("document_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute(f"SELECT {DOCUMENT_COLUMNS} FROM documents d WHERE d.id = ?", (document_id,)).fetchone()
        if row is None:
            raise LibraryError("document_not_found", 404)
        return public_document(row)

    def outline(self, document_id: str) -> dict[str, Any]:
        self.get(document_id)
        with self._db.connect() as conn:
            row = conn.execute("SELECT outline, outline_source, details_version FROM documents WHERE id = ?", (document_id,)).fetchone()
        return {"outline": loads(row["outline"], []), "source": row["outline_source"], "pending": row["details_version"] < 1}

    def cover(self, document_id: str) -> bytes:
        if not valid_document_id(document_id):
            raise LibraryError("document_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT image FROM document_covers WHERE document_id = ?", (document_id,)).fetchone()
        if row is None:
            raise LibraryError("cover_not_found", 404)
        return bytes(row["image"])

    def file_path(self, document_id: str) -> Path:
        with self._db.connect() as conn:
            row = conn.execute("SELECT sha256 FROM documents WHERE id = ?", (document_id,)).fetchone() if valid_document_id(document_id) else None
        if row is None:
            raise LibraryError("document_not_found", 404)
        path = self._config.library_dir / f"{row['sha256']}.pdf"
        if not path.is_file():
            raise LibraryError("document_file_missing", 410, "The PDF file is no longer in the library folder.")
        return path

    def page_text(self, document_id: str, page: int) -> dict[str, Any]:
        self.get(document_id)
        with self._db.connect() as conn:
            row = conn.execute("SELECT page, text, rotation FROM pages WHERE document_id = ? AND page = ?", (document_id, page)).fetchone()
        if row is None:
            raise LibraryError("page_not_found", 404)
        return {"page": row["page"], "text": row["text"]}

    # -- writing -------------------------------------------------------
    async def import_stream(self, chunks: AsyncIterator[bytes], filename: str | None) -> ImportResult:
        temp_dir = self._config.temp_dir
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_path = temp_dir / f"upload-{secrets.token_hex(8)}.part"
        digest = hashlib.sha256()
        size = 0
        head = b""
        try:
            with open(temp_path, "xb") as handle:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > self._config.max_upload_bytes:
                        raise LibraryError("file_too_large", 413,
                                           f"PDFs up to {self._config.max_upload_bytes // (1024 * 1024)} MB are supported.")
                    if len(head) < 1024:
                        head = (head + chunk)[:1024]
                    digest.update(chunk)
                    handle.write(chunk)
            if size == 0:
                raise LibraryError("file_empty", 400, "The file is empty.")
            if b"%PDF-" not in head:
                raise LibraryError("not_a_pdf", 415, "This file is not a PDF.")
            # The admission transaction can wait for the indexer's write lock,
            # so it runs off the event loop.
            return await run_in_threadpool(self._admit, temp_path, digest.hexdigest(), size, display_filename(filename))
        finally:
            if temp_path.exists():
                temp_path.unlink()

    def _admit(self, temp_path: Path, sha256: str, size: int, filename: str) -> ImportResult:
        document_id = sha256[:24]
        target = self._config.library_dir / f"{sha256}.pdf"
        with self._db.transaction() as conn:
            existing = conn.execute("SELECT * FROM documents WHERE sha256 = ?", (sha256,)).fetchone()
            if existing is not None:
                if not target.is_file():
                    os.replace(temp_path, target)
                if existing["status"] in {"failed", "cancelled"}:
                    conn.execute("UPDATE documents SET status='queued', stage=NULL, progress=0, error_code=NULL, updated_at=? WHERE id=?",
                                 (now(), existing["id"]))
                row = conn.execute("SELECT * FROM documents WHERE id = ?", (existing["id"],)).fetchone()
                created = False
            else:
                if not target.is_file():
                    os.replace(temp_path, target)
                stamp = now()
                conn.execute(
                    "INSERT INTO documents(id, sha256, filename, title, size_bytes, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)",
                    (document_id, sha256, filename, title_from_filename(filename), size, stamp, stamp),
                )
                row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
                # The id is the content hash: notes kept from an earlier copy of this exact file open its pages again.
                conn.execute("UPDATE notes SET document_id = ? WHERE document_id IS NULL AND origin_id = ?", (document_id, document_id))
                created = True
        self._on_change()
        return ImportResult(public_document(row), created)

    def rename(self, document_id: str, title: object) -> dict[str, Any]:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise LibraryError("title_invalid", 400, "Use a title of 1 to 200 characters.")
        clean = " ".join("".join(c for c in title if ord(c) >= 32).split())
        self.get(document_id)
        with self._db.transaction() as conn:
            conn.execute("UPDATE documents SET title = ?, updated_at = ? WHERE id = ?", (clean, now(), document_id))
        return self.get(document_id)

    def retry(self, document_id: str) -> dict[str, Any]:
        document = self.get(document_id)
        if document["status"] not in {"failed", "cancelled"} and document["error_code"] is None:
            raise LibraryError("retry_not_needed", 409)
        with self._db.transaction() as conn:
            conn.execute("UPDATE documents SET status='queued', stage=NULL, progress=0, error_code=NULL, updated_at=? WHERE id=?",
                         (now(), document_id))
        self._on_change()
        return self.get(document_id)

    def delete(self, document_id: str, cancel: Callable[[str], None]) -> None:
        self.get(document_id)
        cancel(document_id)
        with self._db.transaction() as conn:
            row = conn.execute("SELECT sha256 FROM documents WHERE id = ?", (document_id,)).fetchone()
            conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            if row is not None:
                # Inside the write lock, so a concurrent upload of the same PDF
                # either sees the old row or restores the file after this.
                self._remove_file(self._config.library_dir / f"{row['sha256']}.pdf")
        self._on_change()

    @staticmethod
    def _remove_file(path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:  # Windows: the viewer may still be reading it; removed at the next start
            log.warning("could not remove a deleted document's file yet (%s)", type(exc).__name__)

    def sweep_orphans(self) -> int:
        """Remove stored PDFs (``<sha256>.pdf``) that no document refers to any more.

        Only files with the library's own content-hash names are considered, so
        nothing a person put in the folder is touched. Returns the count removed.
        """
        try:
            stored = [entry for entry in self._config.library_dir.iterdir() if _STORED.fullmatch(entry.name) and entry.is_file()]
        except FileNotFoundError:
            return 0
        removed = 0
        with self._db.transaction() as conn:
            known = {row["sha256"] for row in conn.execute("SELECT sha256 FROM documents")}
            for entry in stored:
                if entry.name[:-4] not in known:
                    self._remove_file(entry)
                    removed += not entry.exists()
        return removed
