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
        conn.execute("INSERT INTO chunks(document_id,ordinal,page,text,rects) VALUES ('abc',0,2,'Ridge 184 watts','[]')")
        conn.execute("INSERT INTO notes(id,kind,document_id,page,body,conversation_id,message_id,created_at,updated_at) "
                     "VALUES ('n','answer','abc',2,'184 watts','hello','m',1,2)")
        conn.execute("INSERT INTO decks(id,title,created_at,updated_at) VALUES ('d','Physics',1,2)")
        conn.execute("INSERT INTO cards(id,deck_id,ordinal,front,back,document_id,page,box,due_at,reviews,created_at) "
                     "VALUES ('c','d',0,'Power?','184 W','abc',2,2,700,1,1)")
        conn.execute("INSERT INTO reviews(deck_id,card_id,grade,box_before,box_after,at) "
                     "VALUES ('d','c','good',1,2,3)")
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
        assert conn.execute("SELECT text FROM chunks_fts WHERE chunks_fts MATCH 'Ridge'").fetchone()[0] == "Ridge 184 watts"
        assert tuple(conn.execute("SELECT page,body,conversation_id,message_id FROM notes").fetchone()) == (
            2, "184 watts", "hello", "m")
        assert tuple(conn.execute("SELECT c.due_at,c.box,r.grade,c.document_id FROM cards c "
                                  "JOIN reviews r ON c.id=r.card_id JOIN decks d ON d.id=r.deck_id").fetchone()) == (
            700, 2, "good", "abc")
    restored.close()
    with pytest.raises(ValueError):
        backup.preview(archive, dest, info["sha256"])
    with zipfile.ZipFile(archive, "a") as bad:
        bad.writestr("../escape", "bad")
    with pytest.raises(ValueError):
        backup.preview(archive)
    assert not (tmp_path / "escape").exists()


def test_local_profile_transfer(harness, monkeypatch):
    from backend.product import transfer

    client = harness.client

    def send(action, data=b"", **headers):
        return client.post("/api/backup/" + action, content=data, headers={"X-RAG-PDF": "1", **headers})

    assert send("export", Authorization="Bearer invalid").status_code == 403
    assert send("select", b"../unsafe").status_code == 400
    original = send("export")
    assert original.status_code == 200
    data = original.content
    preview = send("preview", data)
    assert preview.status_code == 200
    assert send("restore", data, **{"X-Backup-Digest": "wrong"}).status_code == 400
    assert send("preview", data[:-8]).status_code == 400
    digest = {"X-Backup-Digest": preview.json()["sha256"]}
    restored = send("restore", data, **digest)
    assert restored.status_code == 200
    assert restored.json()["profile"].startswith("Restore-")
    assert send("restore", data, **digest).json()["profile"] != restored.json()["profile"]

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(transfer.backup, "create", full)
    assert send("export").status_code == 400
    assert send("preview", data).status_code == 200
