"""Reading workspace: migrations, outline and cover, notes, search, quoted questions,
editing, export, overviews, flashcards and comparison tables (deterministic Ollama)."""

from __future__ import annotations

import json
import re
import sqlite3
import time

import pymupdf
import pytest

from backend.product.db import _SCHEMA, Database
from backend.product.search import distinct
from backend.product.studio import support
from tests.product.conftest import HEADERS, answer_events, pdf_bytes


MARS = ("The Curiosity rover landed in Gale Crater in August 2012. The spacecraft launched from Cape Canaveral on Nov. 26, 2011. "
        "Its radioisotope power system supplied about 110 watts. The drilled rock was 4.2 billion years old.")
HUBBLE = "The Hubble Space Telescope launched in 1990 and orbits 340 miles above Earth. Hubble is powered by solar arrays."


def ready(harness, text=MARS, name="Mars.pdf", *pages):
    document = harness.upload(pdf_bytes(text, *pages), name)
    return harness.wait_document(document["id"])


def stream(harness, path, body=None):
    with harness.client.stream("POST", path, json=body or {}, headers=HEADERS) as response:
        if response.status_code != 200:
            return response.status_code, json.loads(response.read())
        return 200, answer_events([json.loads(line) for line in response.iter_lines() if line])


# -- migration -------------------------------------------------------------------
def test_schema_1_database_is_backed_up_and_upgraded_in_place(tmp_path):
    path = tmp_path / "state" / "rag-pdf.sqlite3"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    conn.execute("INSERT INTO settings(key, value) VALUES ('schema_version', '1')")
    conn.execute("INSERT INTO documents(id, sha256, filename, title, size_bytes, status, created_at, updated_at) "
                 "VALUES ('aaaaaaaaaaaaaaaaaaaaaaaa', 'f', 'a.pdf', 'Old', 1, 'ready', 1, 1)")
    conn.execute("INSERT INTO conversations(id, title, created_at, updated_at) VALUES ('cccccccccccccccccccc', 'Old chat', 1, 1)")
    conn.execute("INSERT INTO messages(id, conversation_id, seq, role, content, status, created_at) "
                 "VALUES ('mmmmmmmmmmmmmmmmmmmm', 'cccccccccccccccccccc', 1, 'user', 'Where did the rover land?', 'complete', 1)")
    conn.commit()
    conn.close()

    db = Database(path)
    with db.connect() as upgraded:
        assert upgraded.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "8"
        # A title that already existed may have been chosen by hand: it is never regenerated.
        assert upgraded.execute("SELECT title_source FROM conversations").fetchone()[0] == "legacy"
        row = upgraded.execute("SELECT title, outline, details_version FROM documents").fetchone()
        assert tuple(row) == ("Old", "[]", 0)  # data kept, new columns defaulted
        assert upgraded.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
        # Existing messages are searchable after the upgrade.
        hits = upgraded.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'rover'").fetchall()
        assert len(hits) == 1
    backups = list((path.parent / "backups").glob("rag-pdf-schema1-*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as old:
        assert old.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "1"
    db.close()
    # Opening again does not migrate or back up again.
    Database(path).close()
    assert len(list((path.parent / "backups").glob("*.sqlite3"))) == 1


def test_new_database_has_no_backup_and_a_failed_upgrade_changes_nothing(tmp_path, monkeypatch):
    fresh = Database(tmp_path / "fresh" / "db.sqlite3")
    fresh.close()
    assert not (tmp_path / "fresh" / "backups").exists()

    path = tmp_path / "broken" / "db.sqlite3"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    conn.execute("INSERT INTO settings(key, value) VALUES ('schema_version', '1')")
    conn.commit()
    conn.close()
    from backend.product import db as db_module

    monkeypatch.setitem(db_module._MIGRATIONS, 2, db_module._MIGRATIONS[2] + "\nTHIS IS NOT SQL;")
    with pytest.raises(sqlite3.Error):
        Database(path)
    with sqlite3.connect(path) as check:
        assert check.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "1"
        assert check.execute("SELECT name FROM sqlite_master WHERE name = 'notes'").fetchone() is None


# -- outline and cover ---------------------------------------------------------------
def test_bookmarks_become_the_outline_and_the_first_page_a_cover(harness):
    document = pymupdf.open()
    for title in ("Introduction", "Methods", "Results"):
        page = document.new_page()
        page.insert_text((72, 100), f"{title} section with enough words to be searched by the reader.", fontsize=11)
    document.set_toc([[1, "Introduction", 1], [1, "Methods", 2], [2, "Sampling", 2], [1, "Results", 3]])
    data = document.tobytes()
    document.close()
    doc = harness.wait_document(harness.upload(data, "paper.pdf")["id"])
    assert doc["has_cover"] is True and doc["outline_source"] == "bookmarks"
    outline = harness.client.get(f"/api/documents/{doc['id']}/outline").json()
    assert [(entry["title"], entry["page"], entry["level"]) for entry in outline["outline"]] == [
        ("Introduction", 1, 0), ("Methods", 2, 0), ("Sampling", 2, 1), ("Results", 3, 0)]
    cover = harness.client.get(f"/api/documents/{doc['id']}/cover")
    assert cover.status_code == 200 and cover.headers["content-type"] == "image/jpeg" and cover.content[:3] == b"\xff\xd8\xff"
    assert "sandbox" in cover.headers["content-security-policy"]


def test_headings_are_inferred_when_a_pdf_has_no_bookmarks(harness):
    document = pymupdf.open()
    for heading in ("Mission Overview", "Science Payload"):
        page = document.new_page()
        page.insert_text((72, 90), heading, fontsize=20)
        page.insert_textbox(pymupdf.Rect(72, 110, 520, 700), MARS * 3, fontsize=10)
    data = document.tobytes()
    document.close()
    doc = harness.wait_document(harness.upload(data, "facts.pdf")["id"])
    outline = harness.client.get(f"/api/documents/{doc['id']}/outline").json()
    assert outline["source"] == "headings"
    assert [(entry["title"], entry["page"]) for entry in outline["outline"]] == [("Mission Overview", 1), ("Science Payload", 2)]
    assert all(len(entry["rect"]) == 4 for entry in outline["outline"])


def test_documents_prepared_before_details_existed_are_brought_up_to_date(harness):
    doc = ready(harness)
    services = harness.app.app_state.services
    with services.db.transaction() as conn:
        conn.execute("UPDATE documents SET details_version = 0, outline = '[]' WHERE id = ?", (doc["id"],))
        conn.execute("DELETE FROM document_covers")
    assert harness.client.get(f"/api/documents/{doc['id']}/cover").status_code == 404
    assert harness.client.get(f"/api/documents/{doc['id']}/outline").json()["pending"] is True
    services.indexer.wake()
    deadline = time.monotonic() + 20
    while harness.client.get(f"/api/documents/{doc['id']}/outline").json()["pending"] and time.monotonic() < deadline:
        time.sleep(0.05)
    assert harness.client.get(f"/api/documents/{doc['id']}/outline").json()["pending"] is False
    assert harness.client.get(f"/api/documents/{doc['id']}/cover").status_code == 200


# -- notes ------------------------------------------------------------------------
def test_notes_round_trip_export_and_survive_document_removal(harness):
    doc = ready(harness)
    created = harness.post("/api/notes", {"kind": "highlight", "document_id": doc["id"], "page": 1, "quote": "  Curiosity   landed ",
                                          "rects": [[10, 20, 30, 40], ["bad"], [1, 2, 3]], "color": "green"})
    assert created.status_code == 201
    note = created.json()
    assert note["quote"] == "Curiosity landed" and note["rects"] == [[10.0, 20.0, 30.0, 40.0]] and note["document_title"] == "Mars"
    updated = harness.client.patch(f"/api/notes/{note['id']}", json={"body": "Check the date.", "color": "blue"}, headers=HEADERS).json()
    assert updated["body"] == "Check the date." and updated["color"] == "blue"
    harness.post("/api/notes", {"kind": "note", "body": "A loose thought."})
    assert [n["kind"] for n in harness.client.get("/api/notes").json()["notes"]] == ["note", "highlight"]
    assert len(harness.client.get(f"/api/notes?document_id={doc['id']}").json()["notes"]) == 1
    assert len(harness.client.get("/api/notes?q=thought").json()["notes"]) == 1
    export = harness.client.get("/api/notes/export")
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"]
    assert "> Curiosity landed (page 1)" in export.text and "Check the date." in export.text

    assert harness.client.delete(f"/api/documents/{doc['id']}", headers=HEADERS).status_code == 204
    kept = next(n for n in harness.client.get("/api/notes").json()["notes"] if n["kind"] == "highlight")
    assert kept["document_id"] is None and kept["document_title"] == "Mars" and kept["quote"] == "Curiosity landed"


@pytest.mark.parametrize("payload, code", [
    ({"kind": "highlight", "quote": "x"}, "document_not_found"),
    ({"kind": "highlight", "document_id": "a" * 24, "page": 1, "quote": "x"}, "document_not_found"),
    ({"kind": "note", "body": "  "}, "note_empty"),
    ({"kind": "note", "body": "x", "color": "red"}, "note_color_invalid"),
    ({"kind": "bookmark", "body": "x"}, "note_kind_invalid"),
    ({"kind": "note", "body": "x" * 20001}, "note_too_long"),
])
def test_note_validation(harness, payload, code):
    response = harness.post("/api/notes", payload)
    assert response.status_code in {400, 404} and response.json()["error"]["code"] == code


def test_note_writes_need_the_client_header(harness):
    response = harness.client.post("/api/notes", json={"kind": "note", "body": "x"})
    assert response.status_code == 403


# -- search ------------------------------------------------------------------------
def test_search_finds_passages_conversations_notes_and_titles(harness):
    mars = ready(harness)
    ready(harness, HUBBLE, "Hubble.pdf")
    conversation = harness.post("/api/conversations", {"document_ids": [mars["id"]]}).json()
    harness.ask(conversation["id"], "How much power did the radioisotope system supply?")
    harness.post("/api/notes", {"kind": "note", "body": "Remember the solar arrays."})
    results = harness.client.get("/api/search", params={"q": "radioisotope power"}).json()
    assert results["semantic"] is True
    assert results["passages"][0]["document_title"] == "Mars"
    assert results["terms"] == ["radioisotope", "power"]
    assert any(item["id"] == conversation["id"] and item["snippet"] for item in results["conversations"])
    assert harness.client.get("/api/search", params={"q": "solar arrays"}).json()["notes"][0]["body"] == "Remember the solar arrays."
    assert harness.client.get("/api/search", params={"q": "hubble", "scope": "documents"}).json()["documents"][0]["title"] == "Hubble"
    assert harness.client.get("/api/search", params={"q": "x", "scope": "nope"}).status_code == 400


def test_search_falls_back_to_wording_when_ollama_is_down(harness):
    ready(harness)
    harness.fake.fail_embed = "connection refused"
    harness.fake.models = [m for m in harness.fake.models if "embedding" not in m["capabilities"]]
    results = harness.client.get("/api/search", params={"q": "Gale Crater"}).json()
    assert results["semantic"] is False and results["passages"] and results["passages"][0]["match"] == "wording"


def test_overlapping_neighbour_passages_are_listed_once():
    shared = "The rover's electrical power is supplied by a radioisotope power generator that turns heat into electricity. " * 2
    hits = [
        {"document_id": "d", "page": 3, "text": "Earlier text about the wheels. " + shared},
        {"document_id": "d", "page": 3, "text": shared + " Later text about the arm and the cameras on the mast."},
        {"document_id": "d", "page": 9, "text": shared},
        {"document_id": "e", "page": 3, "text": shared},
    ]
    assert [(hit["document_id"], hit["page"]) for hit in distinct(hits)] == [("d", 3), ("d", 9), ("e", 3)]


# -- chat: quotes, edits, export ---------------------------------------------------------
def quote_for(doc, text="The drilled rock was 4.2 billion years old."):
    return {"document_id": doc["id"], "page": 1, "text": text, "rects": [[10, 10, 200, 24]]}


def test_asking_about_a_selection_pins_it_as_the_first_source_and_attaches_its_document(harness):
    doc = ready(harness)
    conversation = harness.post("/api/conversations", {}).json()  # nothing attached yet
    status, events = stream(harness, f"/api/conversations/{conversation['id']}/messages",
                            {"content": "Explain the selected passage.", "quote": quote_for(doc)})
    assert status == 200
    done = events[-1]["message"]
    assert done["mode"] == "documents" and done["sources"][0]["text"] == "The drilled rock was 4.2 billion years old."
    prompt = harness.fake.answer_requests[-1]["messages"][-1]["content"]
    assert "The user selected this passage (excerpt [1], page 1):" in prompt
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert [d["id"] for d in stored["documents"]] == [doc["id"]]
    assert stored["messages"][0]["quote"]["text"] == "The drilled rock was 4.2 billion years old."
    assert "Drilled Rock" in stored["title"]  # titled from the selected passage


@pytest.mark.parametrize("quote", [
    {"document_id": "nope", "page": 1, "text": "x"},
    {"document_id": "a" * 24, "page": 0, "text": "x"},
    {"document_id": "a" * 24, "page": 1, "text": ""},
    {"document_id": "a" * 24, "page": 1, "text": "x" * 4001},
    "a string",
])
def test_invalid_quotes_are_refused(harness, quote):
    conversation = harness.post("/api/conversations", {}).json()
    response = harness.post(f"/api/conversations/{conversation['id']}/messages", {"content": "Explain.", "quote": quote})
    assert response.status_code == 400 and response.json()["error"]["code"] == "quote_invalid"


def test_editing_a_question_replaces_it_and_everything_after_it(harness):
    doc = ready(harness)
    conversation = harness.post("/api/conversations", {"document_ids": [doc["id"]]}).json()
    harness.ask(conversation["id"], "Where did the rover land?")
    harness.ask(conversation["id"], "How old was the rock?")
    first = harness.client.get(f"/api/conversations/{conversation['id']}").json()["messages"][0]
    status, events = stream(harness, f"/api/conversations/{conversation['id']}/messages/{first['id']}/edit",
                            {"content": "When did it launch?"})
    assert status == 200 and events[-1]["type"] == "done"
    messages = harness.client.get(f"/api/conversations/{conversation['id']}").json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"] and messages[0]["content"] == "When did it launch?"
    answer_id = messages[1]["id"]
    assert harness.post(f"/api/conversations/{conversation['id']}/messages/{answer_id}/edit", {"content": "x"}).status_code == 404
    assert harness.post(f"/api/conversations/{conversation['id']}/messages/{first['id']}/edit", {"content": " "}).status_code == 400


def test_retry_keeps_the_selected_passage(harness):
    doc = ready(harness)
    conversation = harness.post("/api/conversations", {"document_ids": [doc["id"]]}).json()
    stream(harness, f"/api/conversations/{conversation['id']}/messages", {"content": "Explain this.", "quote": quote_for(doc)})
    status, events = stream(harness, f"/api/conversations/{conversation['id']}/retry")
    assert status == 200 and events[-1]["message"]["sources"][0]["text"].startswith("The drilled rock")
    messages = harness.client.get(f"/api/conversations/{conversation['id']}").json()["messages"]
    assert len(messages) == 2 and messages[0]["quote"]["text"].startswith("The drilled rock")


def test_conversation_export_lists_cited_passages(harness):
    doc = ready(harness)
    conversation = harness.post("/api/conversations", {"document_ids": [doc["id"]]}).json()
    harness.ask(conversation["id"], "How old was the drilled rock?")
    export = harness.client.get(f"/api/conversations/{conversation['id']}/export")
    assert export.status_code == 200 and export.headers["content-type"].startswith("text/markdown")
    title = harness.client.get(f"/api/conversations/{conversation['id']}").json()["title"]
    assert export.text.startswith(f"# {title}\n") and "Sources:" in export.text and "Mars, page 1" in export.text
    listed = harness.client.get(f"/api/conversations?document_id={doc['id']}").json()["conversations"]
    assert [item["id"] for item in listed] == [conversation["id"]] and listed[0]["document_ids"] == [doc["id"]]


# -- overview ---------------------------------------------------------------------
def test_overview_keeps_only_points_its_passages_support(harness):
    doc = ready(harness)

    def reply(body):
        assert body["format"]["required"] == ["summary", "key_points", "questions"]
        return json.dumps({
            "summary": "Curiosity landed in Gale Crater [1].",
            "key_points": ["The Curiosity rover landed in Gale Crater in August 2012 [1].",
                           "The rover discovered ancient alien fossils on the surface [1].",  # not in the passage
                           "Uncited point about the rover mission here.",
                           "1"],
            "questions": ["Where did Curiosity land?", "not a question", "How old was the drilled rock?"],
        })

    harness.fake.structured = reply
    assert harness.client.get(f"/api/documents/{doc['id']}/overview").json() == {"overview": None}
    status, events = stream(harness, f"/api/documents/{doc['id']}/overview")
    assert status == 200 and [e["type"] for e in events] == ["progress", "progress", "done"]
    overview = events[-1]["overview"]
    assert [p["text"] for p in overview["key_points"]] == ["The Curiosity rover landed in Gale Crater in August 2012 [1]."]
    assert overview["questions"] == ["Where did Curiosity land?", "How old was the drilled rock?"]
    assert overview["sources"][0]["cited"] is True and overview["stale"] is False
    assert harness.client.get(f"/api/documents/{doc['id']}/overview").json()["overview"]["summary"] == "Curiosity landed in Gale Crater [1]."


def test_overview_reports_unreadable_or_ungrounded_replies(harness):
    doc = ready(harness)
    harness.fake.structured = lambda body: "not json"
    status, events = stream(harness, f"/api/documents/{doc['id']}/overview")
    assert events[-1] == {"type": "error", "code": "model_output_invalid", "message": "The model's reply could not be read. Try again."}
    harness.fake.structured = lambda body: json.dumps({"summary": "x", "key_points": [], "questions": []})
    status, events = stream(harness, f"/api/documents/{doc['id']}/overview")
    assert events[-1]["code"] == "overview_failed"
    assert harness.client.get(f"/api/documents/{doc['id']}/overview").json() == {"overview": None}


# -- flashcards --------------------------------------------------------------------
def test_flashcards_are_checked_against_their_passages_and_scheduled(harness):
    doc = ready(harness)

    def reply(body):
        return json.dumps({"cards": [
            {"question": "Where did the Curiosity rover land?", "answer": "Gale Crater", "excerpt": 1},
            {"question": "Where did the Curiosity rover land?", "answer": "Gale Crater", "excerpt": 1},  # repeat
            {"question": "What colour is the rover?", "answer": "Bright purple", "excerpt": 1},  # unsupported
            {"question": "Bad excerpt number here?", "answer": "Gale Crater", "excerpt": 9},
        ]})

    harness.fake.structured = reply
    status, events = stream(harness, "/api/decks", {"document_ids": [doc["id"]], "count": 4})
    assert status == 200 and events[0]["type"] == "created"
    done = events[-1]
    assert done["type"] == "done" and done["rejected"] == 3
    deck = done["deck"]
    assert [(c["front"], c["back"], c["page"], c["box"]) for c in deck["cards"]] == [("Where did the Curiosity rover land?", "Gale Crater", 1, 0)]
    card = deck["cards"][0]
    assert harness.client.get("/api/decks").json()["due"] == 1

    studio = harness.app.app_state.services.studio
    t = 1_800_000_000.0
    assert studio.review(deck["id"], card["id"], "good", at=t)["due_at"] == t + 86400 * 1  # box 1
    assert studio.review(deck["id"], card["id"], "easy", at=t)["box"] == 3
    again = studio.review(deck["id"], card["id"], "again", at=t)
    assert again["box"] == 1 and again["lapses"] == 1 and again["due_at"] == t + 600 and again["reviews"] == 3
    assert harness.post(f"/api/decks/{deck['id']}/cards/{card['id']}/review", {"grade": "maybe"}).status_code == 400
    edited = harness.client.patch(f"/api/decks/{deck['id']}/cards/{card['id']}", json={"back": "Gale Crater, Mars"}, headers=HEADERS).json()
    assert edited["back"] == "Gale Crater, Mars"


def test_a_deck_with_no_supported_cards_is_not_kept(harness):
    doc = ready(harness)
    harness.fake.structured = lambda body: json.dumps({"cards": [{"question": "What colour is the rover?", "answer": "Purple", "excerpt": 1}]})
    status, events = stream(harness, "/api/decks", {"document_ids": [doc["id"]], "count": 4})
    assert events[-1]["code"] == "no_cards"
    assert harness.client.get("/api/decks").json()["decks"] == []


def test_flashcards_from_notes_use_the_highlighted_text(harness):
    doc = ready(harness)
    note = harness.post("/api/notes", {"kind": "highlight", "document_id": doc["id"], "page": 1, "color": "yellow",
                                       "quote": "Its radioisotope power system supplied about 110 watts of electrical power."}).json()
    harness.fake.structured = lambda body: json.dumps({"cards": [{"question": "How much power did the system supply?", "answer": "about 110 watts", "excerpt": 1}]})
    status, events = stream(harness, "/api/decks", {"document_ids": [], "note_ids": [note["id"]], "count": 4, "title": "From notes"})
    deck = events[-1]["deck"]
    assert deck["title"] == "From notes" and deck["cards"][0]["quote"].startswith("Its radioisotope")


# -- comparison tables ---------------------------------------------------------------
def test_comparison_fills_each_cell_from_its_own_document(harness):
    mars = ready(harness)
    hubble = ready(harness, HUBBLE, "Hubble.pdf")

    def reply(body):
        prompt = body["messages"][-1]["content"]
        if "others" in body["format"]["required"]:
            return json.dumps({"others": []})
        if "problem" in body["format"]["required"]:  # relation scoring ranks candidates
            asked = re.search(r"^Field: (.*)$", prompt, re.M).group(1)
            return json.dumps({"describes": f"the {asked.lower()} of the mission", "problem": "none"})
        field = re.search(r"Field to extract: (.*)$", prompt).group(1)
        hubble_doc = "Hubble" in prompt.split("\n")[0]
        if field == "Launch date":
            # Hubble: the model says not found but gives a value its passage states.
            return json.dumps({"found": not hubble_doc, "value": "1990" if hubble_doc else "Nov. 26, 2011", "excerpt": 1})
        if field == "Power source":
            return json.dumps({"found": True, "value": "solar arrays" if hubble_doc else "a fusion reactor", "excerpt": 1})
        return json.dumps({"found": False, "value": "empty string", "excerpt": 1})

    harness.fake.structured = reply
    table = harness.post("/api/comparisons", {"document_ids": [mars["id"], hubble["id"]], "fields": ["Launch date", "Power source", "Mass", "mass"]}).json()
    assert table["fields"] == ["Launch date", "Power source", "Mass"]
    status, events = stream(harness, f"/api/comparisons/{table['id']}/run")
    assert events[0] == {"type": "start", "total": 6} and events[-1]["type"] == "done"
    cells = {(c["document_id"], c["field"]): c for c in events[-1]["comparison"]["cells"]}
    assert cells[(mars["id"], "Launch date")]["value"] == "Nov. 26, 2011" and cells[(mars["id"], "Launch date")]["reason"] == "extracted"
    assert cells[(hubble["id"], "Launch date")]["status"] == "found" and cells[(hubble["id"], "Launch date")]["reason"] == "extracted"
    unsupported = cells[(mars["id"], "Power source")]
    assert (unsupported["status"], unsupported["value"], unsupported["verified"]) == ("not_found", "", False)
    assert cells[(hubble["id"], "Power source")]["value"] == "solar arrays"
    assert cells[(mars["id"], "Mass")]["status"] == "not_found" and cells[(mars["id"], "Mass")]["value"] == ""
    # A request for each cell names only that cell's document.
    for request in [r for r in harness.fake.chat_requests if "format" in r][-6:]:
        prompt = request["messages"][-1]["content"]
        assert ("Mars" in prompt.split("\n")[0]) != ("Hubble" in prompt.split("\n")[0])

    csv_export = harness.client.get(f"/api/comparisons/{table['id']}/export?format=csv")
    assert csv_export.status_code == 200 and "Nov. 26, 2011 (p. 1, extracted; review source)" in csv_export.text and "Not found" in csv_export.text
    assert "fusion reactor" not in csv_export.text and "solar arrays" in csv_export.text
    status, again = stream(harness, f"/api/comparisons/{table['id']}/run")
    assert again[0] == {"type": "start", "total": 0}  # nothing left to fill


def test_comparison_exports_neutralise_spreadsheet_formulas(harness):
    doc = ready(harness)
    harness.fake.structured = lambda body: json.dumps({"found": True, "value": "=HYPERLINK(1)", "excerpt": 1})
    table = harness.post("/api/comparisons", {"document_ids": [doc["id"]], "fields": ["Launch date"], "title": "=cmd"}).json()
    stream(harness, f"/api/comparisons/{table['id']}/run")
    text = harness.client.get(f"/api/comparisons/{table['id']}/export?format=csv").text
    assert ",=HYPERLINK" not in text  # shown as "Unsupported: =HYPERLINK(1)"
    edited = harness.client.put(f"/api/comparisons/{table['id']}/cells", headers=HEADERS,
                                json={"document_id": doc["id"], "field": "Launch date", "value": "=HYPERLINK(2)"})
    assert edited.status_code == 200
    text = harness.client.get(f"/api/comparisons/{table['id']}/export?format=csv").text
    assert "'=HYPERLINK(2) (p. 1, edited)" in text or "'=HYPERLINK(2) (edited)" in text


def test_comparison_marks_removed_documents_and_validates_input(harness):
    doc = ready(harness)
    table = harness.post("/api/comparisons", {"document_ids": [doc["id"]], "fields": ["Launch date"]}).json()
    harness.client.delete(f"/api/documents/{doc['id']}", headers=HEADERS)
    current = harness.client.get(f"/api/comparisons/{table['id']}").json()
    assert current["documents"] == [{"id": doc["id"], "title": "Removed document", "status": "missing"}]
    assert harness.post("/api/comparisons", {"document_ids": [], "fields": ["x"]}).status_code == 400
    assert harness.post("/api/comparisons", {"document_ids": ["a" * 24], "fields": []}).status_code == 400
    assert harness.post("/api/comparisons", {"document_ids": ["a" * 24], "fields": ["x" * 81]}).status_code == 400


def test_support_measures_wording_overlap():
    passage = "The spacecraft launched from Cape Canaveral on Nov. 26, 2011."
    assert support("Nov. 26, 2011", passage) == 1.0
    assert support("launch from Canaveral", passage) == 1.0  # inflection allowed
    assert support("solar arrays", passage) == 0.0
    assert support("", passage) == 0.0


def test_a_deck_interrupted_before_its_first_card_is_not_kept(harness):
    doc = ready(harness)
    harness.fake.fail_chat = "model crashed"
    status, events = stream(harness, "/api/decks", {"document_ids": [doc["id"]], "count": 4})
    assert events[0]["type"] == "created" and events[-1]["type"] == "error"
    assert harness.client.get("/api/decks").json()["decks"] == []
