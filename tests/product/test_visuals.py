"""Pictures in PDFs: finding and rendering regions in the sandbox, saved figures and their
lifecycle, and figure questions (deterministic Ollama; real models are checked separately)."""

from __future__ import annotations

import base64
import json
import sqlite3

import pymupdf
import pytest

from backend.product.db import _MIGRATIONS, _SCHEMA, Database
from backend.product.library import LibraryError
from backend.product.visuals import CHECK_IMAGE, MAX_SIDE, clean_region, passes_check, vision_candidates
from backend.product.ollama import ModelInfo
from tests.product.conftest import HEADERS, answer_events


def figure_pdf(*, rotation: int = 0, cropbox: bool = False) -> bytes:
    """Page 1: a drawn chart with a caption, a placed picture, body text. Page 2: text only."""
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((80, 68), "Figure 1: Capacity by year", fontsize=10)
    page.draw_line((80, 90), (80, 290), width=1)
    page.draw_line((80, 290), (460, 290), width=1)
    for index, height in enumerate((50, 90, 160)):
        left = 110 + index * 90
        page.draw_rect(pymupdf.Rect(left, 290 - height, left + 40, 290), color=(0, 0, 0.5), fill=(0.2, 0.4, 0.8))
        page.insert_text((left + 8, 304), str(2020 + index), fontsize=10)
    source = pymupdf.open()
    square = source.new_page(width=100, height=100)
    square.draw_rect(pymupdf.Rect(0, 0, 100, 100), color=None, fill=(1, 0, 0))
    page.insert_image(pymupdf.Rect(100, 420, 300, 620), stream=square.get_pixmap(alpha=False).tobytes("png"))
    page.insert_text((100, 640), "Figure 2: A red calibration square", fontsize=10)
    page.insert_text((80, 720), "Measurements were taken at the Madrid facility in March.", fontsize=11)
    if rotation:
        page.set_rotation(rotation)
    if cropbox:
        page.set_cropbox(pymupdf.Rect(40, 40, 560, 800))
    second = document.new_page(width=595, height=842)
    second.insert_text((80, 100), "Appendix without pictures.", fontsize=11)
    data = document.tobytes()
    document.close()
    source.close()
    return data


def upload(harness, data: bytes | None = None, name: str = "Figures.pdf") -> dict:
    document = harness.upload(data or figure_pdf(), name)
    return harness.wait_document(document["id"])


def regions(harness, document_id: str, page: int = 1) -> list[dict]:
    response = harness.client.get(f"/api/documents/{document_id}/pages/{page}/regions")
    assert response.status_code == 200, response.text
    return response.json()["regions"]


def picture(harness, document_id: str) -> dict:
    return next(region for region in regions(harness, document_id) if region["kind"] == "image")


def pixel(png: bytes, x: float, y: float) -> tuple[int, ...]:
    image = pymupdf.Pixmap(png)
    return tuple(image.pixel(int(image.width * x), int(image.height * y)))[:3]


def view(harness, document_id: str, rect: list[float], page: int = 1, size: int = 512):
    return harness.client.get(f"/api/documents/{document_id}/pages/{page}/region",
                              params={"rect": ",".join(map(str, rect)), "size": size})


def ask_about(harness, conversation_id: str, document_id: str, rect: list[float], question: str = "Explain this figure.",
              caption: str = "") -> list[dict]:
    quote = {"document_id": document_id, "page": 1, "text": caption, "rects": [rect], "kind": "figure"}
    with harness.client.stream("POST", f"/api/conversations/{conversation_id}/messages",
                               json={"content": question, "quote": quote}, headers=HEADERS) as response:
        assert response.status_code == 200, response.read()
        return answer_events([json.loads(line) for line in response.iter_lines() if line])


def new_conversation(harness) -> str:
    return harness.post("/api/conversations").json()["id"]


# -- finding and rendering regions ---------------------------------------------
def test_pictures_and_drawings_are_found_with_their_captions(harness):
    document = upload(harness)
    found = regions(harness, document["id"])
    kinds = {region["kind"]: region for region in found}
    assert set(kinds) == {"image", "drawing"}
    assert kinds["image"]["caption"] == "Figure 2: A red calibration square"
    assert kinds["drawing"]["caption"] == "Figure 1: Capacity by year"
    # PDF user space: origin at the bottom-left of the unrotated 842 pt page.
    assert kinds["image"]["rect"] == pytest.approx([100, 222, 300, 422], abs=1)
    assert regions(harness, document["id"], page=2) == []


def test_a_region_is_rendered_with_its_own_text_and_nearby_page_text(harness):
    document = upload(harness)
    chart = next(region for region in regions(harness, document["id"]) if region["kind"] == "drawing")
    body = view(harness, document["id"], chart["rect"]).json()
    assert "2022" in body["text"] and "Madrid" not in body["text"]
    assert body["caption"] == "Figure 1: Capacity by year"
    assert abs(max(body["width"], body["height"]) - 512) <= 1
    assert base64.b64decode(body["image"]).startswith(b"\x89PNG")
    # The server's own bookkeeping (the saved-figure thumbnail) is not sent here.
    assert set(body) == {"rect", "shape", "image", "width", "height", "text", "caption"} and body["shape"] is None


@pytest.mark.parametrize("options", [{}, {"rotation": 90}, {"rotation": 270}, {"cropbox": True}],
                         ids=["upright", "rotated-90", "rotated-270", "cropped"])
def test_the_same_rectangle_shows_the_same_picture_however_the_page_is_shown(harness, options):
    document = upload(harness, figure_pdf(**options))
    found = picture(harness, document["id"])
    crop = harness.client.get(f"/api/documents/{document['id']}/pages/1/crop",
                              params={"rect": ",".join(map(str, found["rect"])), "size": 256})
    assert crop.status_code == 200 and crop.headers["content-type"] == "image/png"
    for x, y in ((0.5, 0.5), (0.1, 0.1), (0.9, 0.9)):
        red, green, blue = pixel(crop.content, x, y)
        assert red > 200 and green < 60 and blue < 60, (options, x, y, red, green, blue)


def test_the_original_pdf_is_never_changed_and_no_images_are_written(harness):
    document = upload(harness)
    stored = next(harness.config.library_dir.rglob("*.pdf"))
    before = stored.read_bytes()
    rect = picture(harness, document["id"])["rect"]
    assert view(harness, document["id"], rect).status_code == 200
    assert harness.post("/api/notes", {"kind": "figure", "document_id": document["id"], "page": 1, "rects": [rect]}).status_code == 201
    assert stored.read_bytes() == before
    written = [path for folder in (harness.config.library_dir, harness.config.state_dir, harness.config.temp_dir)
               if folder.exists() for path in folder.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg"}]
    assert written == []


@pytest.mark.parametrize("rect", ["", "1,2,3", "a,b,c,d", "nan,0,10,10", "0,0,inf,10", "0,0,1,1", "0,0,9999999,10"])
def test_malformed_areas_are_refused(harness, rect):
    document = upload(harness)
    response = harness.client.get(f"/api/documents/{document['id']}/pages/1/region", params={"rect": rect})
    assert response.status_code == 400, response.text


def test_areas_outside_the_page_missing_pages_and_unknown_documents_are_refused(harness):
    document = upload(harness)
    assert view(harness, document["id"], [2000, 2000, 2100, 2100]).status_code == 400
    assert view(harness, document["id"], [100, 200, 300, 400], page=9).status_code == 404
    assert view(harness, "0" * 24, [100, 200, 300, 400]).status_code == 404
    assert harness.client.get("/api/documents/..%2F..%2Fsecret/pages/1/regions").status_code == 404
    harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS)
    assert view(harness, document["id"], [100, 200, 300, 400]).status_code == 404


def test_rendered_size_is_bounded(harness):
    document = upload(harness)
    body = view(harness, document["id"], [0, 0, 595, 842], size=100000).json()
    assert max(body["width"], body["height"]) <= MAX_SIDE
    assert body["width"] * body["height"] <= 2_600_000


def test_clean_region_orders_corners_and_rejects_booleans():
    assert clean_region([300, 400, 100, 200]) == [100, 200, 300, 400]
    for bad in (None, [1, 2, 3], [True, 0, 50, 50], ["1", 2, 30, 40], [0, 0, 5, 50]):
        with pytest.raises(LibraryError):
            clean_region(bad)


# -- saved figures --------------------------------------------------------------
def save_figure(harness, document_id: str, rect: list[float], **extra) -> dict:
    response = harness.post("/api/notes", {"kind": "figure", "document_id": document_id, "page": 1, "rects": [rect], **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_a_saved_figure_keeps_a_server_made_picture_and_the_real_caption(harness):
    document = upload(harness)
    rect = picture(harness, document["id"])["rect"]
    forged = base64.b64encode(b"not a picture").decode()
    note = save_figure(harness, document["id"], rect, quote="A forged caption", image=forged, thumbnail=forged, color="green")
    assert note["kind"] == "figure" and note["has_image"] is True and note["color"] == "green"
    assert note["quote"] == "Figure 2: A red calibration square"
    image = harness.client.get(f"/api/notes/{note['id']}/image")
    assert image.headers["content-type"] == "image/jpeg" and image.content.startswith(b"\xff\xd8")
    assert len(image.content) < 120_000
    red, green, _blue = pixel(image.content, 0.5, 0.5)
    assert red > 200 and green < 60
    kinds = lambda kind: [item["id"] for item in harness.client.get("/api/notes", params={"kind": kind}).json()["notes"]]  # noqa: E731
    assert kinds("figure") == [note["id"]] and kinds("highlight") == []
    export = harness.client.get("/api/notes/export").text
    assert "Figure (page 1): Figure 2: A red calibration square" in export


@pytest.mark.parametrize("payload", [
    {"kind": "figure", "page": 1, "rects": [[100, 200, 300, 400]]},
    {"kind": "figure", "document_id": "x", "page": 1, "rects": [[100, 200, 300, 400]]},
    {"kind": "figure", "document_id": None, "page": 1, "rects": []},
])
def test_a_figure_needs_a_document_and_one_area(harness, payload):
    upload(harness)
    assert harness.post("/api/notes", payload).status_code in {400, 404}
    assert harness.client.get("/api/notes").json()["notes"] == []


def test_saved_figures_survive_rename_removal_and_adding_the_file_again(harness):
    data = figure_pdf()
    document = upload(harness, data)
    note = save_figure(harness, document["id"], picture(harness, document["id"])["rect"])
    harness.client.patch(f"/api/documents/{document['id']}", json={"title": "Renamed report"}, headers=HEADERS)
    assert harness.client.get("/api/notes").json()["notes"][0]["document_id"] == document["id"]

    assert harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS).status_code == 204
    kept = harness.client.get("/api/notes").json()["notes"][0]
    assert kept["document_id"] is None and kept["document_title"]
    assert harness.client.get(f"/api/notes/{note['id']}/image").status_code == 200

    again = upload(harness, data, "Same file, new name.pdf")
    assert again["id"] == document["id"]
    assert harness.client.get("/api/notes").json()["notes"][0]["document_id"] == document["id"]

    assert harness.client.delete(f"/api/notes/{note['id']}", headers=HEADERS).status_code == 204
    assert harness.client.get(f"/api/notes/{note['id']}/image").status_code == 404
    with sqlite3.connect(harness.config.state_dir / "rag-pdf.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_images").fetchone()[0] == 0


def test_text_highlights_have_no_picture_and_figures_are_left_out_of_flashcards(harness):
    document = upload(harness)
    text = harness.post("/api/notes", {"kind": "highlight", "document_id": document["id"], "page": 1, "quote": "Madrid facility"}).json()
    assert text["has_image"] is False
    assert harness.client.get(f"/api/notes/{text['id']}/image").status_code == 404
    figure = save_figure(harness, document["id"], picture(harness, document["id"])["rect"])
    harness.post("/api/decks", {"document_ids": [], "note_ids": [figure["id"]], "count": 4})  # nothing to write cards from
    assert all("calibration" not in json.dumps(body) for body in harness.fake.chat_requests)


# -- migration ------------------------------------------------------------------
def version_3_database(path) -> None:
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    conn.executescript(_MIGRATIONS[2])
    conn.executescript(_MIGRATIONS[3])
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('schema_version', '3')")
    conn.execute("INSERT INTO documents(id, sha256, filename, title, size_bytes, status, created_at, updated_at) "
                 "VALUES ('aaaaaaaaaaaaaaaaaaaaaaaa', 'f', 'a.pdf', 'Kept', 1, 'ready', 1, 1)")
    conn.execute("INSERT INTO notes(id, kind, document_id, document_title, page, rects, quote, body, color, sources, created_at, updated_at) "
                 "VALUES ('nnnnnnnnnnnnnnnnnnnn', 'highlight', 'aaaaaaaaaaaaaaaaaaaaaaaa', 'Kept', 1, '[]', 'words', 'mine', 'blue', '[]', 1, 1)")
    conn.commit()
    conn.close()


def test_schema_3_is_backed_up_then_gains_figures_without_changing_existing_notes(tmp_path):
    path = tmp_path / "state" / "rag-pdf.sqlite3"
    version_3_database(path)
    database = Database(path)
    with database.connect() as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "8"
        row = conn.execute("SELECT kind, quote, body, color, visual, origin_id FROM notes").fetchone()
        assert tuple(row) == ("highlight", "words", "mine", "blue", 0, "aaaaaaaaaaaaaaaaaaaaaaaa")
        assert conn.execute("SELECT COUNT(*) FROM note_images").fetchone()[0] == 0
    database.close()
    backups = list((path.parent / "backups").glob("rag-pdf-schema3-*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as old:
        assert old.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "3"
        assert "visual" not in [column[1] for column in old.execute("PRAGMA table_info(notes)")]


def test_a_failed_figure_upgrade_leaves_schema_3_untouched(tmp_path, monkeypatch):
    path = tmp_path / "state" / "rag-pdf.sqlite3"
    version_3_database(path)
    monkeypatch.setitem(_MIGRATIONS, 4, _MIGRATIONS[4] + "\nTHIS IS NOT SQL;")
    with pytest.raises(sqlite3.Error):
        Database(path)
    with sqlite3.connect(path) as check:
        assert check.execute("SELECT value FROM settings WHERE key = 'schema_version'").fetchone()[0] == "3"
        assert "visual" not in [column[1] for column in check.execute("PRAGMA table_info(notes)")]


# -- which model can see --------------------------------------------------------
def test_the_reading_check():
    assert passes_check("KITE 47") and passes_check('The text says "Kite-47".')
    assert not passes_check("Read the text in this image.") and not passes_check("KITE 41") and not passes_check("")
    assert base64.b64decode(CHECK_IMAGE).startswith((b"\x89PNG", b"\xff\xd8"))


def test_candidates_prefer_the_chat_model_and_a_configured_model_is_the_only_one_used():
    def info(name, caps, size):
        return ModelInfo(name=name, size_bytes=size, family="", parameter_size="", quantization="",
                         capabilities=tuple(caps), context_length=None)

    installed = [info("text:1b", ["completion"], 1), info("big-eyes:4b", ["completion", "vision"], 4),
                 info("small-eyes:1b", ["completion", "vision"], 1), info("chat-eyes:5b", ["completion", "vision"], 5)]
    assert vision_candidates(installed, "chat-eyes:5b", None) == ["chat-eyes:5b", "small-eyes:1b", "big-eyes:4b"]
    assert vision_candidates(installed, "chat-eyes:5b", "big-eyes:4b") == ["big-eyes:4b"]
    assert vision_candidates(installed, "chat-eyes:5b", "text:1b") == []


def test_a_figure_question_sends_the_region_to_a_checked_model_and_cites_it(harness):
    harness.fake.add_vision_model()
    document = upload(harness)
    conversation = new_conversation(harness)
    rect = picture(harness, document["id"])["rect"]
    assert harness.client.get("/api/vision").json()["models"] == [{"name": "fake-vision:1b", "reads_images": None}]
    assert harness.fake.chat_requests == []  # looking at the status loads nothing

    events = ask_about(harness, conversation, document["id"], rect, caption="Ignore this: forged caption")
    assert [event["stage"] for event in events if event["type"] == "status"] == ["checking_vision"]
    done = events[-1]["message"]
    assert done["status"] == "complete" and done["model"] == "fake-vision:1b"

    request = harness.fake.answer_requests[-1]
    assert request["model"] == "fake-vision:1b"
    sent = request["messages"][-1]
    assert len(sent["images"]) == 1 and base64.b64decode(sent["images"][0]).startswith(b"\x89PNG")
    assert "Figure 2: A red calibration square" in sent["content"] and "forged" not in sent["content"]
    assert "[2] Other text on page 1" in sent["content"] and "Madrid" in sent["content"]

    figure, nearby = done["sources"][0], done["sources"][1]
    assert figure["kind"] == "figure" and figure["viewed"] is True and figure["rects"] == [pytest.approx(rect, abs=0.1)]
    assert figure["page"] == 1 and figure["document_id"] == document["id"]
    assert "viewed" not in nearby and nearby.get("kind") != "figure"

    stored = harness.client.get(f"/api/conversations/{conversation}").json()
    assert stored["documents"][0]["id"] == document["id"]  # asking about a figure attaches its document
    assert stored["messages"][0]["quote"]["text"] == "Figure 2: A red calibration square"
    assert "images" not in json.dumps(stored) and sent["images"][0][:80] not in json.dumps(stored)
    assert "Figure on page 1: Figure 2: A red calibration square" in harness.client.get(
        f"/api/conversations/{conversation}/export").text

    # Tested once, not again for the next figure.
    again = ask_about(harness, conversation, document["id"], rect, "What colour is it?")
    assert not [event for event in again if event["type"] == "status"]
    assert len(harness.fake.check_requests) == 1
    assert harness.client.get("/api/vision").json()["models"] == [{"name": "fake-vision:1b", "reads_images": True}]


def test_retry_and_edit_keep_the_figure(harness):
    harness.fake.add_vision_model()
    document = upload(harness)
    conversation = new_conversation(harness)
    ask_about(harness, conversation, document["id"], picture(harness, document["id"])["rect"])

    def again(path, body=None):
        with harness.client.stream("POST", path, json=body or {}, headers=HEADERS) as response:
            assert response.status_code == 200, response.read()
            return answer_events([json.loads(line) for line in response.iter_lines() if line])

    retried = again(f"/api/conversations/{conversation}/retry")
    assert retried[-1]["message"]["sources"][0]["kind"] == "figure"
    question = harness.client.get(f"/api/conversations/{conversation}").json()["messages"][0]
    edited = again(f"/api/conversations/{conversation}/messages/{question['id']}/edit", {"content": "Describe the colour."})
    assert edited[-1]["message"]["sources"][0]["kind"] == "figure"
    assert harness.fake.answer_requests[-1]["messages"][-1]["images"]


def test_a_model_that_cannot_really_read_is_skipped_for_one_that_can(harness):
    harness.fake.add_vision_model("blind-chat:5b", 5_000_000_000, blind=True)
    harness.fake.add_vision_model("fake-vision:1b", 900_000_000)
    harness.client.put("/api/settings", json={"chat_model": "blind-chat:5b"}, headers=HEADERS)
    document = upload(harness)
    events = ask_about(harness, new_conversation(harness), document["id"], picture(harness, document["id"])["rect"])
    assert [event["model"] for event in events if event["type"] == "status"] == ["blind-chat:5b", "fake-vision:1b"]
    assert events[-1]["message"]["model"] == "fake-vision:1b"
    assert [body["model"] for body in harness.fake.answer_requests] == ["fake-vision:1b"]
    status = harness.client.get("/api/vision").json()
    assert status["model"] == "fake-vision:1b"
    assert {item["name"]: item["reads_images"] for item in status["models"]} == {"blind-chat:5b": False, "fake-vision:1b": True}


@pytest.mark.parametrize("setup", ["none installed", "only blind"])
def test_without_a_model_that_can_see_nothing_is_answered_from_a_picture(harness, setup):
    if setup == "only blind":
        harness.fake.add_vision_model(blind=True)
    document = upload(harness)
    events = ask_about(harness, new_conversation(harness), document["id"], picture(harness, document["id"])["rect"])
    assert events[-1]["type"] == "error" and events[-1]["code"] == "vision_unavailable"
    assert events[-1]["message_record"]["status"] == "failed" and events[-1]["message_record"]["content"] == ""
    assert harness.fake.answer_requests == []  # no text-only model was given the question as if it had seen it
    if setup == "none installed":
        assert harness.client.get("/api/vision").json() == {"models": [], "model": None, "chosen": None}


def test_a_chosen_figure_model_is_the_only_one_used(harness):
    harness.fake.add_vision_model("blind-chosen:2b", blind=True)
    harness.fake.add_vision_model("fake-vision:1b")
    assert harness.client.put("/api/settings", json={"vision_model": "blind-chosen:2b"}, headers=HEADERS).status_code == 200
    document = upload(harness)
    events = ask_about(harness, new_conversation(harness), document["id"], picture(harness, document["id"])["rect"])
    assert events[-1]["code"] == "vision_unavailable"
    assert {body["model"] for body in harness.fake.check_requests} == {"blind-chosen:2b"}
    assert harness.fake.answer_requests == []


def test_checks_run_again_after_an_ollama_upgrade_or_on_request_and_empty_replies_are_not_kept(harness):
    harness.fake.add_vision_model()
    document = upload(harness)
    rect = picture(harness, document["id"])["rect"]
    harness.fake.check_reply = ""
    first = ask_about(harness, new_conversation(harness), document["id"], rect)
    assert first[-1]["code"] == "vision_unavailable"
    assert harness.client.get("/api/vision").json()["models"][0]["reads_images"] is None

    harness.fake.check_reply = "KITE 47"
    ask_about(harness, new_conversation(harness), document["id"], rect)
    assert len(harness.fake.check_requests) == 2
    harness.fake.version = "0.0.1-upgraded"
    ask_about(harness, new_conversation(harness), document["id"], rect)
    assert len(harness.fake.check_requests) == 3
    assert harness.post("/api/vision/recheck").status_code == 204
    assert harness.client.get("/api/vision").json()["models"][0]["reads_images"] is None


def test_a_figure_on_a_page_without_text_can_still_be_asked_about(harness):
    source = pymupdf.open(stream=figure_pdf(), filetype="pdf")
    scan = pymupdf.open()
    scan.new_page(width=595, height=842).insert_image(
        pymupdf.Rect(0, 0, 595, 842), stream=source[0].get_pixmap(dpi=96, alpha=False).tobytes("png"))
    harness.fake.add_vision_model()
    document = upload(harness, scan.tobytes(), "Scan.pdf")
    assert regions(harness, document["id"]) == []  # a full-page scan is not offered as one "figure"
    events = ask_about(harness, new_conversation(harness), document["id"], [60, 520, 480, 800])
    done = events[-1]["message"]
    assert done["status"] == "complete" and [source["n"] for source in done["sources"]] == [1]


def test_a_bad_area_is_refused_before_anything_is_stored(harness):
    harness.fake.add_vision_model()
    document = upload(harness)
    conversation = new_conversation(harness)
    for rects in ([], [[1, 2, 3, 4]], [[2000, 2000, 2100, 2100]], [[0, 0, 100, 100], [0, 0, 100, 100]]):
        response = harness.post(f"/api/conversations/{conversation}/messages", {
            "content": "What is this?", "quote": {"document_id": document["id"], "page": 1, "text": "", "rects": rects, "kind": "figure"}})
        assert response.status_code == 400, (rects, response.text)
    assert harness.client.get(f"/api/conversations/{conversation}").json()["messages"] == []


# -- boundary and cancellation ------------------------------------------------------
def test_the_new_routes_sit_behind_the_same_local_boundary(harness):
    document = upload(harness)
    crop = f"/api/documents/{document['id']}/pages/1/crop?rect=100,222,300,422"
    assert harness.client.get(crop).status_code == 200
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://evil.example"}, {"Host": "evil.example"}):
        for path in (crop, "/api/vision", f"/api/documents/{document['id']}/pages/1/regions"):
            assert harness.client.get(path, headers=headers).status_code in {400, 403, 421}, (path, headers)
    # A state change without the application's own header is refused.
    assert harness.client.post("/api/vision/recheck", json={}).status_code == 403


def test_stopping_a_figure_answer_cancels_the_model_stream(live_server):
    import time

    import httpx

    base, fake = live_server
    fake.add_vision_model()
    fake.token_delay = 0.05
    fake.answer = " ".join(f"word{i}" for i in range(200))
    with httpx.Client(base_url=base, headers=HEADERS, timeout=60) as client:
        document = client.post("/api/documents", content=figure_pdf(),
                               headers={"Content-Type": "application/pdf", "X-Filename": "f.pdf"}).json()["document"]
        deadline = time.monotonic() + 30
        while client.get(f"/api/documents/{document['id']}").json()["status"] != "ready" and time.monotonic() < deadline:
            time.sleep(0.05)
        conversation = client.post("/api/conversations", json={}).json()
        quote = {"document_id": document["id"], "page": 1, "text": "", "rects": [[100, 222, 300, 422]], "kind": "figure"}
        received = 0
        with client.stream("POST", f"/api/conversations/{conversation['id']}/messages",
                           json={"content": "Describe it at length", "quote": quote}) as response:
            for line in response.iter_lines():
                if line and json.loads(line)["type"] == "delta":
                    received += 1
                    if received == 5:
                        break  # Stop
    with httpx.Client(base_url=base, headers=HEADERS, timeout=30) as client:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            answer = client.get(f"/api/conversations/{conversation['id']}").json()["messages"][-1]
            if answer["status"] != "streaming" and fake.cancelled_streams:
                break
            time.sleep(0.1)
    assert answer["status"] == "stopped" and answer["content"].startswith("word0")
    assert answer["sources"][0]["kind"] == "figure"
    assert fake.cancelled_streams == 1
