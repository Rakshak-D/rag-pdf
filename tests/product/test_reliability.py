"""Background comparison jobs, figures found for ordinary questions, hand-written flashcards,
title spelling, and the schema 6 upgrade."""

from __future__ import annotations

import sqlite3
import time

import pytest

from backend.product import figures as figure_module
from backend.product.chat import best_match, repair_title
from backend.product.db import _MIGRATIONS, Database
from backend.product.jobs import ComparisonJobs
from tests.product.conftest import HEADERS, pdf_bytes
from tests.product.test_intelligence import database_at
from tests.product.test_visuals import figure_pdf, upload


REPORT = ("Launch date is 20 August 1977 for the spacecraft. Mass is 722 kilograms at the start. "
          "Authors are the mission science team members. Methods include flyby imaging of four planets.")
FIELDS = ["Launch date", "Mass", "Authors", "Methods"]


def table(harness, documents, fields=FIELDS, title="Missions"):
    response = harness.post("/api/comparisons", {"document_ids": [d["id"] for d in documents], "fields": fields, "title": title})
    assert response.status_code in {200, 201}, response.text
    return response.json()


def start(harness, comparison, **body):
    response = harness.post(f"/api/comparisons/{comparison['id']}/run", {"background": True, **body})
    assert response.status_code == 202, response.text
    return response.json()


def read(harness, comparison):
    return harness.client.get(f"/api/comparisons/{comparison['id']}").json()


def wait(harness, comparison, test, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = read(harness, comparison)
        if test(current):
            return current
        time.sleep(0.03)
    raise AssertionError(f"job did not reach the expected state: {read(harness, comparison)['job']}")


def finished(current):
    return current["job"]["status"] not in {"queued", "running"}


def report(harness, name="Report.pdf", text=REPORT):
    return harness.wait_document(harness.upload(pdf_bytes(text), name)["id"])


# -- comparison jobs ----------------------------------------------------------------
def test_a_table_is_filled_without_anyone_watching(harness):
    comparison = table(harness, [report(harness)])
    job = start(harness, comparison)
    assert job["status"] in {"queued", "running"} and job["total"] == 4
    done = wait(harness, comparison, finished)  # only reads: no stream is held open
    assert done["job"]["status"] == "completed" and done["job"]["remaining"] == [] and len(done["cells"]) == 4
    assert harness.client.get("/api/jobs").json() == {"jobs": []}


def test_cancel_keeps_finished_cells_and_resume_does_only_the_rest(harness):
    harness.fake.token_delay = 0.05
    comparison = table(harness, [report(harness)])
    start(harness, comparison)
    wait(harness, comparison, lambda c: len(c["cells"]) >= 1)
    cancelled = harness.post(f"/api/comparisons/{comparison['id']}/cancel").json()["job"]
    assert cancelled["status"] == "cancelled"
    kept = {(c["document_id"], c["field"]): c["value"] for c in read(harness, comparison)["cells"]}
    assert 1 <= len(kept) < 4
    time.sleep(0.4)
    assert len(read(harness, comparison)["cells"]) == len(kept)  # nothing carried on
    harness.fake.token_delay = 0.0
    resumed = start(harness, comparison)
    assert resumed["total"] == 4 - len(kept)
    done = wait(harness, comparison, finished)
    assert done["job"]["status"] == "completed" and len(done["cells"]) == 4
    assert all(next(c["value"] for c in done["cells"] if (c["document_id"], c["field"]) == key) == value for key, value in kept.items())


def test_a_second_table_waits_its_turn_and_can_be_cancelled_alone(harness):
    harness.fake.token_delay = 0.05
    document = report(harness)
    first, second = table(harness, [document]), table(harness, [document], ["Mass"], "Second")
    start(harness, first)
    assert start(harness, second)["status"] == "queued"
    assert [j["status"] for j in harness.client.get("/api/jobs").json()["jobs"]].count("running") <= 1
    assert harness.post(f"/api/comparisons/{second['id']}/cancel").json()["job"]["status"] == "cancelled"
    assert wait(harness, first, finished)["job"]["status"] == "completed"
    assert read(harness, second)["cells"] == []


def test_starting_a_running_table_again_does_not_duplicate_work(harness):
    harness.fake.token_delay = 0.05
    comparison = table(harness, [report(harness)])
    first = start(harness, comparison)
    assert start(harness, comparison)["total"] == first["total"]
    assert len(wait(harness, comparison, finished)["cells"]) == 4


def test_failed_cells_are_the_only_ones_retried(harness):
    harness.fake.fail_chat = "model crashed"
    comparison = table(harness, [report(harness)], ["Mass", "Authors"])
    start(harness, comparison)
    done = wait(harness, comparison, finished)
    assert {c["status"] for c in done["cells"]} == {"failed"}
    harness.fake.fail_chat = None
    assert start(harness, comparison)["total"] == 2
    assert "failed" not in {c["status"] for c in wait(harness, comparison, finished)["cells"]}


def test_work_cut_off_by_a_restart_is_reported_as_interrupted(harness):
    comparison = table(harness, [report(harness)])
    start(harness, comparison)
    wait(harness, comparison, finished)
    database = Database(harness.config.database_path)
    with database.transaction() as conn:
        conn.execute("UPDATE comparison_jobs SET status = 'running'")
    jobs = ComparisonJobs(database, None)  # what a new process does when it opens the same data
    assert jobs.get(comparison["id"])["status"] == "interrupted" and jobs.active() == []


def test_deleting_a_table_stops_its_work(harness):
    harness.fake.token_delay = 0.05
    comparison = table(harness, [report(harness)])
    start(harness, comparison)
    response = harness.client.delete(f"/api/comparisons/{comparison['id']}", headers=HEADERS)
    assert response.status_code == 204
    assert harness.client.get("/api/jobs").json() == {"jobs": []}
    assert harness.client.get(f"/api/comparisons/{comparison['id']}").status_code == 404


def test_a_whole_document_search_stays_with_the_cell_it_was_asked_for(harness, monkeypatch):
    from backend.product.studio import Studio as studio_type
    original, seen = studio_type.fill_cell, []

    async def watched(self, comparison_id, document_id, field, thorough=False):
        seen.append((field, thorough))
        return await original(self, comparison_id, document_id, field, thorough)

    monkeypatch.setattr(studio_type, "fill_cell", watched)
    harness.fake.token_delay = 0.05
    document = report(harness)
    comparison = table(harness, [document])
    start(harness, comparison)
    start(harness, comparison, cell={"document_id": document["id"], "field": "Methods"}, thorough=True)
    wait(harness, comparison, finished)
    assert dict(seen) == {"Launch date": False, "Mass": False, "Authors": False, "Methods": True}


def test_cancel_of_an_unknown_table_is_refused(harness):
    assert harness.post("/api/comparisons/0123456789abcdef0123/cancel").status_code == 404


# -- figures for ordinary questions ---------------------------------------------------
@pytest.mark.parametrize("question", ["explain about the mission with images", "Show and explain the landing mechanism.",
                                      "Compare the diagrams in these two documents.", "Which figure demonstrates this finding?",
                                      "Explain the chart and cite its source.", "explain Figure 2", "show me the sky crane"])
def test_questions_about_pictures_are_recognised(question):
    assert figure_module.wants_figures(question)


@pytest.mark.parametrize("question", ["Where did the rover land?", "Summarise this without images", "I want to figure out the date",
                                      "What were the mission goals?"])
def test_other_questions_cost_nothing_extra(question):
    assert not figure_module.wants_figures(question)


def conversation(harness, *documents):
    return harness.post("/api/conversations", {"document_ids": [d["id"] for d in documents]}).json()["id"]


def figures_in(message):
    return [source for source in message["sources"] if source.get("kind") == "figure"]


def test_a_question_about_pictures_brings_figures_that_a_vision_model_looked_at(harness):
    harness.fake.add_vision_model()
    document = upload(harness)
    events = harness.ask(conversation(harness, document), "Show me the red calibration square figure")
    stages = [event["stage"] for event in events if event["type"] == "status"]
    assert stages[0] == "finding_figures" and "examining_figures" in stages
    message = events[-1]["message"]
    found = figures_in(message)
    assert found and all(source["auto"] and source["document_id"] == document["id"] and source["page"] == 1 for source in found)
    assert any("red calibration square" in source["text"].lower() for source in found)
    assert all(len(source["rects"]) == 1 for source in found)
    assert [s["viewed"] for s in found] == [bool(s.get("observation")) for s in found]
    assert any(source["viewed"] for source in found) and any(not source["extra"] for source in found)
    looks = [body for body in harness.fake.answer_requests if body["messages"][-1].get("images")]
    assert looks and all(len(body["messages"][-1]["images"]) == 1 for body in looks)
    answer = harness.fake.answer_requests[-1]
    assert "never say that you cannot show images" in answer["messages"][0]["content"]
    assert "Figure on page 1" in answer["messages"][-1]["content"] and "images" not in answer["messages"][-1]


def test_without_a_vision_model_figures_are_shown_but_never_called_examined(harness):
    document = upload(harness)
    message = harness.ask(conversation(harness, document), "Explain the chart figure")[-1]["message"]
    found = figures_in(message)
    assert message["status"] == "complete" and found
    assert not any(source["viewed"] or source.get("observation") for source in found)
    assert "figures_not_examined" in [notice["code"] for notice in message["notices"]]
    assert "was not examined" in harness.fake.answer_requests[-1]["messages"][-1]["content"]


def test_an_ordinary_question_does_not_look_for_figures(harness):
    harness.fake.add_vision_model()
    document = upload(harness)
    events = harness.ask(conversation(harness, document), "Where were the measurements taken?")
    assert not [event for event in events if event["type"] == "status"] and not figures_in(events[-1]["message"])
    with sqlite3.connect(harness.config.database_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM figure_scans").fetchone()[0] == 0  # nothing was scanned at upload either


def test_a_document_without_pictures_says_none_were_found(harness):
    document = report(harness)
    message = harness.ask(conversation(harness, document), "Show me a picture of the spacecraft")[-1]["message"]
    assert not figures_in(message) and "no_figures_found" in [notice["code"] for notice in message["notices"]]
    assert "No figures could be found" in harness.fake.answer_requests[-1]["messages"][-1]["content"]


def test_each_document_is_represented_and_each_is_listed_once(harness):
    first = upload(harness, figure_pdf(), "One.pdf")
    second = upload(harness, figure_pdf(rotation=90), "Two.pdf")
    chat = conversation(harness, first, second)
    message = harness.ask(chat, "Compare the figures in these two documents")[-1]["message"]
    assert {source["document_id"] for source in figures_in(message)} == {first["id"], second["id"]}
    assert "mean all 2 attached documents" in harness.fake.answer_requests[-1]["messages"][-1]["content"]
    with sqlite3.connect(harness.config.database_path) as conn:
        before = conn.execute("SELECT document_id, scanned_at FROM figure_scans ORDER BY document_id").fetchall()
    harness.ask(chat, "Show the figures again")
    with sqlite3.connect(harness.config.database_path) as conn:
        assert conn.execute("SELECT document_id, scanned_at FROM figure_scans ORDER BY document_id").fetchall() == before
    assert harness.client.delete(f"/api/documents/{first['id']}", headers=HEADERS).status_code in {200, 204}
    with sqlite3.connect(harness.config.database_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM document_figures WHERE document_id = ?", (first["id"],)).fetchone()[0] == 0


def test_page_furniture_and_decoration_are_not_figures():
    def figure(page, rect, caption="", kind="image", area=0.1):
        return {"page": page, "rect": rect, "caption": caption, "kind": kind, "area": area}

    logo = [figure(page, [10, 10, 90, 90]) for page in (1, 2, 3)]
    kept = figure_module._without_repeats([*logo, figure(2, [100, 200, 400, 500])])
    assert [f["rect"] for f in kept] == [[100, 200, 400, 500]]
    assert not figure_module._keep(figure(1, [0, 0, 1, 1], area=0.01))
    assert not figure_module._keep(figure(1, [0, 0, 1, 1], kind="drawing"))
    assert figure_module._keep(figure(1, [0, 0, 1, 1], "Figure 1: x", "drawing", 0.01))


def test_when_no_figure_is_cited_the_one_the_answer_describes_is_shown():
    offered = [{"text": "The landing site, Gale Crater, is about the size of Connecticut."},
               {"text": "Curiosity touches down after being lowered by its Sky Crane."}]
    assert best_match("The upper stage acted as a sky crane, lowering the rover.", offered) is offered[1]
    assert best_match("Nothing related at all.", offered) is offered[0]


@pytest.mark.parametrize("title, trusted, expected", [
    ("Marks mission explanation", "explain about mars mission with images Mars science laboratory", "Mars mission explanation"),
    ("Rover landing system", "how did the rover land", "Rover landing system"),
    ("Hubble image overview", "show the pictures Highlights of hubbles exploration", "Hubble image overview"),
    ("Solar capacity data", "explain the chart", "Solar capacity data"),
])
def test_a_misspelled_title_word_is_put_back_and_good_titles_are_left_alone(title, trusted, expected):
    assert repair_title(title, trusted) == expected


# -- flashcards written by the reader --------------------------------------------------
def add(harness, **body):
    return harness.post("/api/cards", {"front": "What is shown?", "back": "A square.", **body})


def test_a_card_from_a_figure_keeps_the_servers_reading_of_it(harness):
    document = upload(harness)
    regions = harness.client.get(f"/api/documents/{document['id']}/pages/1/regions").json()["regions"]
    rect = next(r for r in regions if r["kind"] == "image")["rect"]
    response = add(harness, deck_title="From figures", document_id=document["id"], page=1, rects=[rect], visual=True,
                   quote="forged caption")
    assert response.status_code == 201, response.text
    card = response.json()["card"]
    assert card["visual"] is True and card["quote"] == "Figure 2: A red calibration square" and card["page"] == 1
    assert card["rects"] == [pytest.approx(rect, abs=0.1)] and card["document_title"] == document["title"]
    deck = harness.client.get(f"/api/decks/{response.json()['deck_id']}").json()
    assert deck["total"] == 1 and deck["due"] == 1 and deck["next_due"] is None and deck["difficult"] == 0


def test_a_passage_card_joins_a_deck_and_review_schedules_it(harness):
    document = report(harness)
    first = add(harness, deck_title="Notes", document_id=document["id"], page=1, quote="Mass is  722 kilograms.", rects=[[1, 2, 3, 4]]).json()
    second = add(harness, deck_id=first["deck_id"]).json()
    assert second["deck_id"] == first["deck_id"] and first["card"]["quote"] == "Mass is 722 kilograms."
    url = f"/api/decks/{first['deck_id']}/cards/{first['card']['id']}/review"
    assert harness.post(url, {"grade": "again"}).status_code == 200
    deck = harness.client.get(f"/api/decks/{first['deck_id']}").json()
    assert deck["total"] == 2 and deck["due"] == 1 and deck["difficult"] == 1 and deck["next_due"] > time.time() + 500


@pytest.mark.parametrize("body", [
    {"deck_title": "x", "front": "  "}, {"deck_title": "x", "back": "b" * 1001}, {"deck_title": ""}, {},
    {"deck_id": "0123456789abcdef0123"}, {"deck_title": "x", "document_id": "a" * 24, "page": 1},
    {"deck_title": "x", "visual": True}, {"deck_title": "x", "visual": True, "document_id": "a" * 24, "page": 1, "rects": [[0, 0, 9, 9]]},
])
def test_invalid_cards_are_refused_and_leave_no_deck(harness, body):
    response = add(harness, **body)
    assert 400 <= response.status_code < 500, response.text
    assert harness.client.get("/api/decks").json()["decks"] == []


def test_a_card_cannot_point_past_the_document(harness):
    document = report(harness)
    assert add(harness, deck_title="x", document_id=document["id"], page=9).status_code == 400
    assert harness.client.get("/api/decks").json()["decks"] == []


# -- schema 6 ---------------------------------------------------------------------------
def test_a_failed_upgrade_to_7_preserves_the_schema_6_backup(tmp_path, monkeypatch):
    path = tmp_path / "state" / "rag-pdf.sqlite3"
    database_at(path, 6)
    monkeypatch.setitem(_MIGRATIONS, 7, _MIGRATIONS[7] + "\nTHIS IS NOT SQL;")
    with pytest.raises(sqlite3.Error):
        Database(path)
    backup = next((path.parent / "backups").glob("rag-pdf-schema6-*.sqlite3"))
    for copy in (path, backup):
        with sqlite3.connect(copy) as conn:
            assert conn.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0] == "6"
            assert conn.execute("SELECT title FROM documents").fetchone()[0] == "Kept"
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert "embedding_key" not in [column[1] for column in conn.execute("PRAGMA table_info(documents)")]


def test_a_failed_upgrade_to_6_leaves_schema_5_untouched(tmp_path, monkeypatch):
    path = tmp_path / "state" / "rag-pdf.sqlite3"
    database_at(path, 5)
    monkeypatch.setitem(_MIGRATIONS, 6, _MIGRATIONS[6] + "\nTHIS IS NOT SQL;")
    with pytest.raises(sqlite3.Error):
        Database(path)
    with sqlite3.connect(path) as check:
        assert check.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "5"
        assert "visual" not in [column[1] for column in check.execute("PRAGMA table_info(cards)")]
        assert check.execute("SELECT name FROM sqlite_master WHERE name IN ('comparison_jobs', 'document_figures')").fetchone() is None


def test_a_schema_5_backup_restores_to_a_working_database(tmp_path):
    path = tmp_path / "state" / "rag-pdf.sqlite3"
    database_at(path, 5)
    with sqlite3.connect(path) as prior:
        prior.executescript("""
            INSERT INTO decks(id, title, created_at, updated_at) VALUES ('deck', 'Retained deck', 1, 1);
            INSERT INTO cards(id, deck_id, ordinal, front, back, due_at, created_at)
                VALUES ('card', 'deck', 1, 'Front', 'Back', 1, 1);
            INSERT INTO reviews(deck_id, card_id, grade, box_before, box_after, at)
                VALUES ('deck', 'card', 'good', 1, 2, 1);
            INSERT INTO comparisons(id, title, document_ids, fields, created_at, updated_at)
                VALUES ('table', 'Retained table', '["aaaaaaaaaaaaaaaaaaaaaaaa"]', '["Mass"]', 1, 1);
            INSERT INTO comparison_cells(comparison_id, document_id, field, status, value, reason, created_at)
                VALUES ('table', 'aaaaaaaaaaaaaaaaaaaaaaaa', 'Mass', 'found', '720 kg', 'manual', 1);
            INSERT INTO memories(id, text, created_at, updated_at) VALUES ('memory', 'Retained memory', 1, 1);
        """)
    Database(path).close()
    backup = next((path.parent / "backups").glob("rag-pdf-schema5-*.sqlite3"))
    restored = tmp_path / "restored" / "rag-pdf.sqlite3"
    restored.parent.mkdir()
    restored.write_bytes(backup.read_bytes())
    assert restored.read_bytes() == backup.read_bytes()
    database = Database(restored)  # upgrades the restored copy again
    with database.connect() as conn:
        assert conn.execute("SELECT title FROM documents").fetchone()[0] == "Kept"
        assert conn.execute("SELECT content FROM messages").fetchone()[0] == "Where?"
        assert conn.execute("SELECT body FROM notes").fetchone()[0] == "mine"
        assert tuple(conn.execute("SELECT value, reason FROM comparison_cells").fetchone()) == ("720 kg", "manual")
        assert tuple(conn.execute("SELECT grade, box_after FROM reviews").fetchone()) == ("good", 2)
        assert conn.execute("SELECT text FROM memories").fetchone()[0] == "Retained memory"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    database.close()
