import hashlib
import zipfile

import pytest

from backend.product import backup
from backend.product.db import Database


@pytest.mark.parametrize("originals", [True, False])
def test_snapshot_roundtrip_and_rejection(tmp_path, originals):
    db = Database(tmp_path / "sample.sqlite3")
    pdf = b"%PDF-1.7 synthetic fixture"
    key = hashlib.sha256(pdf).hexdigest()
    (tmp_path / (key + ".pdf")).write_bytes(pdf)
    with db.transaction() as conn:
        conn.execute("INSERT INTO settings VALUES ('cloud.slot','synthetic-protected-secret')")
        conn.execute("INSERT INTO settings VALUES ('user.temperature','0.1')")
        conn.execute("INSERT INTO documents(id,sha256,filename,title,size_bytes,status,created_at,updated_at) "
                     "VALUES ('abc',?,'test.pdf','test',1,'ready',1,2)", (key,))
        conn.execute("INSERT INTO conversations(id,title,created_at,updated_at) VALUES ('hello','Hello',1,2)")
        conn.execute("INSERT INTO messages(id,conversation_id,seq,role,content,status,created_at) "
                     "VALUES ('m','hello',1,'user','Unfinished question','complete',1)")
    db.close()
    archive = tmp_path / "test.zip"
    backup.create(db.path, archive, tmp_path if originals else None)
    assert b"synthetic-protected-secret" not in archive.read_bytes()
    info = backup.preview(archive)
    assert info["rows"]["messages"] == 1
    dest = tmp_path / "restored"
    with pytest.raises(ValueError):
        backup.preview(archive, dest, "0" * 64)
    backup.preview(archive, dest, info["sha256"])
    assert (dest / "Library" / (key + ".pdf")).exists() == originals
    restored = Database(dest / "State/rag-pdf.sqlite3")
    with restored.connect() as conn:
        assert conn.execute("SELECT value FROM settings WHERE key='user.temperature'").fetchone()[0] == "0.1"
        assert conn.execute("SELECT content FROM messages_fts WHERE messages_fts MATCH 'question'").fetchone()
    restored.close()
    with pytest.raises(ValueError):
        backup.preview(archive, dest, info["sha256"])
    with zipfile.ZipFile(archive, "a") as bad:
        bad.writestr("../escape", "bad")
    with pytest.raises(ValueError):
        backup.preview(archive)
    assert not (tmp_path / "escape").exists()
