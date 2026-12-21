"""SQLite persistence: documents, chunks, vectors, full-text index, conversations.

One database file holds all product state, so a document's chunks, vectors and
lexical index are written in one transaction and can never disagree. WAL mode
lets the API read while the indexing worker writes.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Iterator


SCHEMA_VERSION = 8

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    title TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    page_count INTEGER,
    status TEXT NOT NULL CHECK (status IN ('queued', 'processing', 'ready', 'failed', 'cancelled')),
    stage TEXT,
    progress REAL NOT NULL DEFAULT 0,
    error_code TEXT,
    warnings TEXT NOT NULL DEFAULT '[]',
    text_page_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    embedding_model TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    indexed_at REAL
);

CREATE TABLE IF NOT EXISTS pages (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    width REAL NOT NULL,
    height REAL NOT NULL,
    rotation INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (document_id, page)
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    rects TEXT NOT NULL,
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS chunks_by_document ON chunks(document_id, ordinal);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS chunks_fts_insert AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_fts_delete AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_documents (
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    added_at REAL NOT NULL,
    PRIMARY KEY (conversation_id, document_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('complete', 'streaming', 'stopped', 'failed')),
    mode TEXT CHECK (mode IN ('general', 'documents')),
    model TEXT,
    sources TEXT NOT NULL DEFAULT '[]',
    scope TEXT NOT NULL DEFAULT '[]',
    notices TEXT NOT NULL DEFAULT '[]',
    error_code TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages(conversation_id, seq);
"""


# Each migration upgrades the schema by one version inside one transaction.
# Version 1 is the base schema above; a new database runs every migration too,
# so fresh and upgraded databases take exactly the same path.
_MIGRATIONS: dict[int, str] = {
    2: """
ALTER TABLE documents ADD COLUMN outline TEXT NOT NULL DEFAULT '[]';
ALTER TABLE documents ADD COLUMN outline_source TEXT;
ALTER TABLE documents ADD COLUMN details_version INTEGER NOT NULL DEFAULT 0;

CREATE TABLE document_covers (
    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    image BLOB NOT NULL,
    media_type TEXT NOT NULL
);

CREATE TABLE notes (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('highlight', 'passage', 'answer', 'note')),
    document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    document_title TEXT,
    page INTEGER,
    rects TEXT NOT NULL DEFAULT '[]',
    quote TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT 'yellow' CHECK (color IN ('yellow', 'green', 'blue', 'pink')),
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    message_id TEXT,
    sources TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX notes_by_document ON notes(document_id, page);
CREATE INDEX notes_by_time ON notes(updated_at);

CREATE TABLE overviews (
    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    summary TEXT NOT NULL,
    key_points TEXT NOT NULL DEFAULT '[]',
    questions TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL DEFAULT '[]',
    indexed_at REAL,
    created_at REAL NOT NULL
);

CREATE TABLE decks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    document_ids TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE cards (
    id TEXT PRIMARY KEY,
    deck_id TEXT NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    document_title TEXT,
    page INTEGER,
    quote TEXT NOT NULL DEFAULT '',
    rects TEXT NOT NULL DEFAULT '[]',
    box INTEGER NOT NULL DEFAULT 0,
    due_at REAL NOT NULL,
    reviews INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    reviewed_at REAL,
    created_at REAL NOT NULL
);
CREATE INDEX cards_by_deck ON cards(deck_id, ordinal);
CREATE INDEX cards_by_due ON cards(due_at);

CREATE TABLE comparisons (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    document_ids TEXT NOT NULL,
    fields TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE comparison_cells (
    comparison_id TEXT NOT NULL REFERENCES comparisons(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL,
    field TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('found', 'not_found', 'failed')),
    value TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0,
    page INTEGER,
    quote TEXT NOT NULL DEFAULT '',
    rects TEXT NOT NULL DEFAULT '[]',
    model TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (comparison_id, document_id, field)
);

ALTER TABLE messages ADD COLUMN quote TEXT;

CREATE VIRTUAL TABLE messages_fts USING fts5(
    content, content='messages', content_rowid='rowid', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER messages_fts_insert AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER messages_fts_delete AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
END;
CREATE TRIGGER messages_fts_update AFTER UPDATE OF content ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
    INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
END;
INSERT INTO messages_fts(messages_fts) VALUES ('rebuild');
""",
    # v3: where a conversation title came from (so a generated title never
    # overwrites one the user chose), why a comparison cell has the state it
    # has, and a log of flashcard reviews (Study shows real activity).
    3: """
ALTER TABLE conversations ADD COLUMN title_source TEXT NOT NULL DEFAULT 'auto';
-- Titles that already exist may have been chosen by hand: never regenerate them.
UPDATE conversations SET title_source = 'legacy' WHERE title != 'New conversation';

ALTER TABLE comparison_cells ADD COLUMN reason TEXT;

CREATE TABLE reviews (
    id INTEGER PRIMARY KEY,
    deck_id TEXT NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL,
    grade TEXT NOT NULL CHECK (grade IN ('again', 'hard', 'good', 'easy')),
    box_before INTEGER NOT NULL,
    box_after INTEGER NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX reviews_by_time ON reviews(at);
""",
    # v4: saved figures. A visual note keeps a small picture of the region, so it stays readable if the
    # document is removed, and ``origin_id`` (the document's content id) lets it reconnect when the
    # same file is added again.
    4: """
ALTER TABLE notes ADD COLUMN visual INTEGER NOT NULL DEFAULT 0;
ALTER TABLE notes ADD COLUMN origin_id TEXT;
UPDATE notes SET origin_id = document_id;
CREATE INDEX notes_by_origin ON notes(origin_id);
CREATE TABLE note_images (
    note_id TEXT PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
    image BLOB NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL
);
""",
    # Thinking, comparison coverage and alternatives, freeform figure outlines, and user memory.
    5: """
ALTER TABLE conversations ADD COLUMN thinking TEXT;
ALTER TABLE messages ADD COLUMN thinking TEXT;
ALTER TABLE messages ADD COLUMN thinking_ms INTEGER;
ALTER TABLE comparison_cells ADD COLUMN searched INTEGER;
ALTER TABLE comparison_cells ADD COLUMN total INTEGER;
ALTER TABLE comparison_cells ADD COLUMN alternatives TEXT NOT NULL DEFAULT '[]';
ALTER TABLE notes ADD COLUMN shape TEXT;

CREATE TABLE memories (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'typed',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
""",
    # Comparison jobs that outlive requests, the figure index used by chat, and flashcards with pictures.
    6: """
CREATE TABLE comparison_jobs (
    comparison_id TEXT PRIMARY KEY REFERENCES comparisons(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'interrupted')),
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    todo TEXT NOT NULL DEFAULT '[]',
    thorough INTEGER NOT NULL DEFAULT 0,
    document_id TEXT,
    field TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE figure_scans (
    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    pages_scanned INTEGER NOT NULL,
    page_count INTEGER NOT NULL,
    scanned_at REAL NOT NULL
);

CREATE TABLE document_figures (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    page INTEGER NOT NULL,
    kind TEXT NOT NULL,
    rect TEXT NOT NULL,
    shape TEXT,
    caption TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '',
    area REAL NOT NULL DEFAULT 0,
    embedding BLOB,
    embedding_model TEXT,
    PRIMARY KEY (document_id, ordinal)
);

ALTER TABLE cards ADD COLUMN visual INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cards ADD COLUMN shape TEXT;
""",
    7: """
ALTER TABLE documents ADD COLUMN embedding_key TEXT;
INSERT OR IGNORE INTO settings(key, value)
    SELECT 'index.active_model', json_quote(MIN(embedding_model)) FROM documents
    WHERE status='ready' AND chunk_count>0
    HAVING COUNT(DISTINCT embedding_model)=1;
CREATE TABLE staged_embeddings (
    chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    build_key TEXT NOT NULL,
    embedding BLOB NOT NULL
);
""",
    # v8: picture-derived vectors. Every vector space (passage, caption or picture) is registered with the
    # exact model and preprocessing that made it; figure vectors share one table, namespaced by space, so
    # spaces that cannot be compared never meet and an earlier configuration's vectors can be used again.
    # The previous passage index is archived at a model switch for the same reason. Additive only: the
    # v6 caption columns on document_figures are left in place, unused.
    8: """
CREATE TABLE embedding_spaces (
    key TEXT PRIMARY KEY,
    modality TEXT NOT NULL CHECK (modality IN ('passage', 'caption', 'image')),
    model TEXT NOT NULL,
    digest TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    recipe TEXT NOT NULL,
    config TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE figure_vectors (
    space_key TEXT NOT NULL REFERENCES embedding_spaces(key) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    region_key TEXT NOT NULL,
    content_key TEXT NOT NULL,
    page INTEGER NOT NULL,
    rect TEXT NOT NULL,
    embedding BLOB,
    error_code TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (space_key, document_id, region_key)
);
CREATE INDEX figure_vectors_by_document ON figure_vectors(document_id);
ALTER TABLE document_figures ADD COLUMN region_key TEXT NOT NULL DEFAULT '';
CREATE TABLE passage_archive (
    chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    space_key TEXT NOT NULL,
    embedding BLOB NOT NULL,
    PRIMARY KEY (chunk_id, space_key)
);
""",
}


class Database:
    """Thread-local SQLite connections to one database file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists() and self.path.stat().st_size > 0
        with self.connect() as conn:
            conn.executescript(_SCHEMA)
            row = conn.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()
            if row is None:
                conn.execute("INSERT INTO settings(key, value) VALUES ('schema_version', '1')")
                version = 1
                existed = False
            else:
                version = int(json.loads(row["value"]))
            if version > SCHEMA_VERSION:
                raise RuntimeError("database_schema_newer_than_application")
            if version < SCHEMA_VERSION and existed:
                self._backup(conn, version)
            for target in range(version + 1, SCHEMA_VERSION + 1):
                self._migrate(conn, target)
        self.schema_version = SCHEMA_VERSION

    def _backup(self, conn: sqlite3.Connection, version: int) -> None:
        """Copy the database before upgrading it, so an upgrade can always be undone by hand."""
        folder = self.path.parent / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{self.path.stem}-schema{version}-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
        backup = sqlite3.connect(target)
        try:
            conn.backup(backup)
        finally:
            backup.close()

    @staticmethod
    def _migrate(conn: sqlite3.Connection, target: int) -> None:
        # executescript() commits implicitly, so the whole upgrade is one explicit
        # transaction written as a script: it applies completely or not at all.
        script = _MIGRATIONS[target]
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{script}\n"
                               f"UPDATE settings SET value = '{int(target)}' WHERE key = 'schema_version';\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._open()
            self._local.conn = conn
        yield conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize writers inside this process; SQLite serializes across processes."""
        with self._write_lock, self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


def now() -> float:
    return time.time()


def loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except ValueError:
        return default


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
