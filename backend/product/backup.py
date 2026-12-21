"""Offline logical backups. Restore to a new, private directory, never over a live profile."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from .db import SCHEMA_VERSION, Database

TABLES = (
    "documents", "pages", "chunks", "conversations", "conversation_documents", "messages",
    "document_covers", "notes", "overviews", "decks", "cards", "comparisons", "comparison_cells",
    "reviews", "note_images", "memories", "figure_scans", "document_figures", "embedding_spaces",
    "figure_vectors", "passage_archive", "settings",
)
PREFERENCES = {"user.temperature", "user.context_window", "user.max_answer_tokens", "user.sources_per_answer",
               "user.keep_alive", "user.thinking", "user.retrieval_mode"}
LIMIT = 4 * 1024**3
FORMAT = f"rag-pdf/desktop/1/schema-{SCHEMA_VERSION}"


def require(condition):
    if not condition:
        raise ValueError("Incompatible or damaged backup")


def encode(blob):
    if not isinstance(blob, bytes):
        raise TypeError("Unexpected field")
    return {"bytes": base64.b64encode(blob).decode("ascii")}


def decode(value):
    require(set(value) == {"bytes"})
    return base64.b64decode(value["bytes"], validate=True)


def copy(source, dest=None):
    digest = hashlib.sha256()
    while block := source.read(1024 * 1024):
        digest.update(block)
        if dest is not None:
            dest.write(block)
    return digest.hexdigest()


def create(database: Path, target: Path, library: Path | None = None):
    """No encrypted slots, platform credentials, transient jobs or browser profile."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        require(db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone() == (str(SCHEMA_VERSION),))
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            pending = Path(tmp) / "backup"
            with zipfile.ZipFile(pending, "x") as archive:
                digest = hashlib.sha256()
                with archive.open("records", "w", force_zip64=True) as stream:
                    for table in TABLES:
                        for row in db.execute(f"SELECT * FROM {table}"):
                            if table == "settings" and row[0] not in PREFERENCES:
                                continue
                            data = (json.dumps([table, row], default=encode, ensure_ascii=False) + "\n").encode()
                            require(len(data) <= 64 * 1024**2)
                            digest.update(data)
                            stream.write(data)
                if library is not None:
                    for (sha,) in db.execute("SELECT sha256 FROM documents"):
                        require(re.fullmatch("[0-9a-f]{64}", sha))
                        path = library / (sha + ".pdf")
                        require(path.is_file() and not path.is_symlink())
                        with path.open("rb") as src, archive.open(path.name, "w") as dst:
                            require(copy(src, dst) == sha)
                archive.writestr("manifest", json.dumps([FORMAT, digest.hexdigest(), library is not None]))
            preview(pending)
            # Atomic no-replace publish on the same filesystem.
            target.hardlink_to(pending)


def preview(path: Path, destination: Path | None = None, expected: str | None = None):
    with path.open("rb") as raw:
        sha = copy(raw)
        if destination is not None:
            require(expected == sha and not destination.exists())
        raw.seek(0)
        with zipfile.ZipFile(raw) as archive:
            names = set(archive.namelist())
            require(len(names) == len(archive.infolist()) <= 10002)
            require(sum(item.file_size for item in archive.infolist()) <= LIMIT)
            require(archive.getinfo("manifest").file_size <= 512)
            version, checksum, originals = json.loads(archive.read("manifest"))
            require(version == FORMAT and isinstance(originals, bool))
            counts = dict.fromkeys(TABLES, 0)
            with tempfile.TemporaryDirectory(dir=destination.parent if destination else None) as tmp:
                root = Path(tmp) / "profile"
                library = root / "Library"
                library.mkdir(parents=True)
                database = Database(root / "State" / "rag-pdf.sqlite3")
                try:
                    with database.transaction() as db, archive.open("records") as rows:
                        statements = {}
                        for table in TABLES:
                            columns = list(db.execute(f"PRAGMA table_info({table})"))
                            statements[table] = f"INSERT INTO {table} VALUES ({','.join('?' for _ in columns)})"
                        digest = hashlib.sha256()
                        while line := rows.readline(64 * 1024**2 + 1):
                            require(len(line) <= 64 * 1024**2)
                            digest.update(line)
                            table, row = json.loads(line, object_hook=decode)
                            require(table in statements and isinstance(row, list))
                            require(table != "settings" or row[0] in PREFERENCES)
                            db.execute(statements[table], row)
                            counts[table] += 1
                        require(digest.hexdigest() == checksum)
                        db.execute("INSERT INTO settings VALUES ('user.keyword_only','true')")
                        db.execute("INSERT INTO settings VALUES ('cloud.paused','true')")
                        pdfs = set()
                        for (key,) in db.execute("SELECT sha256 FROM documents"):
                            require(re.fullmatch("[0-9a-f]{64}", key))
                            if originals:
                                name = key + ".pdf"
                                pdfs.add(name)
                                with archive.open(name) as src, (library / name).open("xb") as dst:
                                    require(copy(src, dst) == key)
                        require(names == {"records", "manifest"} | pdfs)
                        require(not db.execute("PRAGMA foreign_key_check").fetchone())
                        require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
                finally:
                    database.close()
                if destination:
                    require(not destination.exists())
                    root.rename(destination)
            return {"sha256": sha, "originals": originals, "rows": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("create", "preview", "restore"))
    parser.add_argument("archive", type=Path)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    if args.command == "create":
        if not args.database:
            parser.error("--database required")
        create(args.database, args.archive, args.library)
    elif args.command == "restore":
        if not args.destination or not args.sha256:
            parser.error("Specify a new --destination and the --sha256 from preview")
        print(preview(args.archive, args.destination, args.sha256))
    else:
        print(preview(args.archive))


if __name__ == "__main__":
    main()
