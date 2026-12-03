"""Picture search: pixel vectors, the lifecycle of the picture index, and pictures in ordinary chat.

The fake multimodal model really reads the picture it is sent (its dominant colour) and embeds it
like that colour's name, so a figure is only found by its pixels if its pixels reached the model.
Real-model retrieval quality is measured separately (docs/product/MULTIMODAL-REPORT.md).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time

import pymupdf
import pytest

from backend.product import figures, providers
from backend.product.db import Database, SCHEMA_VERSION
from backend.product.ollama import OllamaError
from backend.product.providers import Calibration
from backend.product.research_embeddings import BGE, OPENCLIP, ResearchEmbeddings
from backend.product.settings import Settings, pick_embedding_model, pick_visual_model

from .conftest import HEADERS


MULTI = "fake-multi:1b"
DIGEST = "c" * 64
NOMIC = "nomic-embed-text:latest"
RGB = {"red": (214, 30, 30), "blue": (28, 70, 200), "green": (24, 150, 60), "yellow": (240, 200, 20), "purple": (130, 40, 160)}


def square(colour: str) -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 240, 180), False)
    pixmap.set_rect(pixmap.irect, RGB[colour])
    return pixmap.tobytes("png")


def picture_pdf(*pages: tuple[str, list[str]]) -> bytes:
    """Each page: its text, and uncaptioned coloured pictures stacked under it."""
    document = pymupdf.open()
    for text, colours in pages:
        page = document.new_page(width=595, height=842)
        page.insert_textbox(pymupdf.Rect(60, 50, 535, 200), text, fontsize=11)
        for index, colour in enumerate(colours):
            page = document[-1]
            page.insert_image(pymupdf.Rect(80, 240 + index * 250, 400, 440 + index * 250), stream=square(colour))
    data = document.tobytes()
    document.close()
    return data


@pytest.fixture
def calibrated(monkeypatch):
    # On the fake's word-count vectors a true match scores about 0.3 and an unrelated picture 0.
    monkeypatch.setitem(providers.CALIBRATIONS, DIGEST, Calibration(0.28, 0.2, 0.2, 0.9))


def wait_for(condition, timeout: float = 40.0, message: str = "condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {message}")


def services(harness):
    return harness.app.app_state.services


def retrieval(harness) -> dict:
    return harness.client.get("/api/status").json()["retrieval"]


def vectors(harness, modality: str = "image") -> list[sqlite3.Row]:
    with services(harness).db.connect() as conn:
        return conn.execute("SELECT v.* FROM figure_vectors v JOIN embedding_spaces s ON s.key = v.space_key "
                            "WHERE s.modality = ? ORDER BY v.document_id, v.page, v.region_key", (modality,)).fetchall()


def settled(harness, model: str = MULTI):
    state = {}

    def done():
        nonlocal state
        state = retrieval(harness)
        return (state["active_visual_model"] == model and state["pixel_search"] and not state["figures"]["documents_pending"]
                and not state["switching"] and state)
    try:
        return wait_for(done, message=f"the picture index of {model}")
    except AssertionError as exc:
        app = services(harness)
        worker = app.indexer._thread
        current = app.indexer._current
        raise AssertionError(f"{exc}; retrieval={state!r}; worker_alive={worker is not None and worker.is_alive()}; "
                             f"current_document={current.document_id if current else None}; "
                             f"qualification_running={app.pictures._qualification_thread is not None}; "
                             f"worker_error={app.pictures._failure!r}") from exc


def put(harness, **changes):
    response = harness.client.put("/api/settings", json=changes, headers=HEADERS)
    assert response.status_code == 200, response.text


def ready(harness, data: bytes, name: str = "colours.pdf") -> dict:
    document = harness.upload(data, name)
    return harness.wait_document(document["id"])


def conversation(harness, *documents) -> str:
    return harness.post("/api/conversations", {"document_ids": [doc["id"] for doc in documents]}).json()["id"]


def last_answer(events: list[dict]) -> dict:
    assert events[-1]["type"] == "done", events[-1]
    return events[-1]["message"]


def figures_in(message: dict) -> list[dict]:
    return [source for source in message["sources"] if source.get("kind") == "figure"]


COLOURS = [("The survey describes a red marker buoy anchored in the harbour.", ["red"]),
           ("A second section covers instrument calibration and maintenance logs.", ["blue"])]


# ------------------------------------------------------------------ the index

def test_blocked_visual_qualification_does_not_block_passages(harness, calibrated, monkeypatch):
    app = services(harness)
    entered, release = threading.Event(), threading.Event()
    qualify = app.pictures.checks.qualify

    def blocked(model, digest):
        entered.set()
        assert release.wait(20)
        return qualify(model, digest)

    monkeypatch.setattr(app.pictures.checks, "qualify", blocked)
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    app.indexer.invalidate_models()
    try:
        first = harness.upload(picture_pdf(*COLOURS))
        assert harness.wait_document(first["id"], timeout=8)["status"] == "ready"
        assert entered.wait(8)
        second = harness.upload(picture_pdf(*reversed(COLOURS)), name="second.pdf")
        assert harness.wait_document(second["id"], timeout=8)["status"] == "ready"
        assert not retrieval(harness)["pixel_search"]
        message = last_answer(harness.ask(conversation(harness, first), "Show me pictures of a yellow submarine."))
        assert not figures_in(message)
        assert "still being prepared" in message["content"]
        assert "figures_index_pending" in {notice["code"] for notice in message["notices"]}
        assert "no_matching_figure" not in {notice["code"] for notice in message["notices"]}
    finally:
        release.set()
    assert settled(harness)["active_visual_model"] == MULTI


def test_qualification_does_not_cache_a_result_across_runtime_change(harness, monkeypatch):
    checks = services(harness).pictures.checks
    runtime = "first-runtime"
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    monkeypatch.setattr(checks._backend, "version", lambda: runtime)

    def change_runtime(_model):
        nonlocal runtime
        runtime = "second-runtime"
        return True

    monkeypatch.setattr(checks, "_run", change_runtime)
    with pytest.raises(OllamaError) as error:
        checks.qualify(MULTI, DIGEST)
    assert error.value.code == "embedding_model_changed"
    assert checks.known(MULTI, DIGEST) is None
    runtime = "first-runtime"
    assert checks.known(MULTI, DIGEST) is None


def test_stopping_indexer_cancels_picture_qualification_between_requests(harness, calibrated, monkeypatch):
    app = services(harness)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    requests = []
    embed_images = app.embeddings.embed_images
    qualify = app.pictures.checks.qualify

    def blocked(*args, **kwargs):
        requests.append(args[0])
        entered.set()
        assert release.wait(10)
        return embed_images(*args, **kwargs)

    def tracked(*args, **kwargs):
        try:
            return qualify(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(app.embeddings, "embed_images", blocked)
    monkeypatch.setattr(app.pictures.checks, "qualify", tracked)
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    try:
        ready(harness, picture_pdf(*COLOURS))
        assert entered.wait(8)
        app.indexer.stop(timeout=0)
    finally:
        release.set()
    assert finished.wait(8)
    assert requests == [MULTI]
    assert app.pictures.checks.known(MULTI, DIGEST) is None


def test_late_embedding_timeout_does_not_requeue_a_cancelled_document(harness, monkeypatch):
    app = services(harness)
    entered, release = threading.Event(), threading.Event()
    embed = app.embeddings.embed
    cancel = app.indexer.cancel

    def timed_out(*args, **kwargs):
        entered.set()
        assert release.wait(20)
        raise OllamaError("ollama_timeout")

    monkeypatch.setattr(app.embeddings, "embed", timed_out)
    monkeypatch.setattr(app.indexer, "cancel", lambda document_id: cancel(document_id, wait=0))
    doc = harness.upload(picture_pdf(*COLOURS))
    try:
        assert entered.wait(8)
        assert harness.post(f"/api/documents/{doc['id']}/cancel", {}).status_code == 200
        assert app.library.get(doc["id"])["status"] == "cancelled"
    finally:
        release.set()
    assert app.indexer.wait_idle(8)
    assert app.library.get(doc["id"])["status"] == "cancelled"
    monkeypatch.setattr(app.embeddings, "embed", embed)
    assert harness.post(f"/api/documents/{doc['id']}/retry", {}).status_code == 200
    assert harness.wait_document(doc["id"], timeout=8)["status"] == "ready"


def test_caption_cache_retains_only_two_generations(harness):
    app = services(harness)
    document_id = "a" * 24
    with app.db.transaction() as conn:
        conn.execute("INSERT INTO documents(id,sha256,filename,title,size_bytes,status,created_at,updated_at) "
                     "VALUES (?,?,?,?,1,'ready',1,1)", (document_id, "test", "test.pdf", "Test"))
    region = {"region_key": "test-figure", "page": 1, "rect": [0, 0, 10, 10]}
    for generation in range(4):
        app.chat._figures._store(document_id, f"caption-{generation}:4", "caption", NOMIC,
                                 str(generation) * 64, "figure-caption-v1", [(region, "content", bytes(16), None)])
    with app.db.connect() as conn:
        keys = [row[0] for row in conn.execute("SELECT key FROM embedding_spaces WHERE modality='caption' ORDER BY key")]
        cached = [row[0] for row in conn.execute("SELECT space_key FROM figure_vectors ORDER BY space_key")]
    assert keys == ["caption-2:4", "caption-3:4"]
    assert cached == keys

def test_uploaded_pictures_are_embedded_from_their_pixels(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    document = ready(harness, picture_pdf(*COLOURS))
    state = settled(harness)
    assert state["figures"] == {"total": 2, "indexed": 2, "failed": 0, "documents_pending": 0}
    assert state["mode"] == "specialized" and state["chosen"] is None and state["unasked_pictures"]
    rows = vectors(harness)
    assert len(rows) == 2 and {row["document_id"] for row in rows} == {document["id"]}
    assert rows[0]["embedding"] != rows[1]["embedding"], "different pixels give different vectors"
    # the passages kept their own model: an automatic choice never changes the text index
    assert harness.client.get(f"/api/documents/{document['id']}").json()["embedding_model"] == NOMIC
    with services(harness).db.connect() as conn:
        spaces = {row["modality"]: row for row in conn.execute("SELECT * FROM embedding_spaces")}
    assert spaces["image"]["model"] == MULTI and spaces["image"]["digest"] == DIGEST
    config = json.loads(spaces["image"]["config"])
    assert config["preprocessing"]["region_long_side"] == 512 and config["normalization"] == "l2-float32"
    assert spaces["passage"]["model"] == NOMIC
    assert spaces["image"]["key"] != spaces["passage"]["key"]


def test_finished_regions_are_not_embedded_again_after_a_restart(harness, calibrated, tmp_path):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    before = harness.fake.image_inputs[MULTI]
    indexer = services(harness).indexer
    indexer.stop()
    indexer._stop.clear()
    indexer.start()
    assert indexer.wait_idle(20)
    assert harness.fake.image_inputs[MULTI] == before


def test_an_interrupted_build_resumes_with_only_what_is_missing(harness, calibrated, monkeypatch):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    monkeypatch.setattr(figures, "RENDER_BATCH", 1)
    harness.fake.image_delay = 0.4
    ready(harness, picture_pdf(("Page one.", ["red", "blue"]), ("Page two.", ["green", "yellow"])))
    wait_for(lambda: 1 <= len(vectors(harness)) < 4, message="a partly built index")
    indexer = services(harness).indexer
    indexer.stop()
    held = len(vectors(harness))
    assert 1 <= held < 4
    state = retrieval(harness)
    assert state["figures"]["indexed"] == held and state["figures"]["documents_pending"] == 1  # partial, and says so
    embedded = harness.fake.image_inputs[MULTI]
    harness.fake.image_delay = 0
    indexer._stop.clear()
    indexer.start()
    wait_for(lambda: len(vectors(harness)) == 4, message="the rest of the index")
    # the qualification pictures are not repeated, nor any finished region (one batch may have been in flight)
    assert harness.fake.image_inputs[MULTI] - embedded <= 4 - held + 1


def test_removing_a_document_removes_its_vectors_and_a_new_upload_builds_afresh(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    data = picture_pdf(*COLOURS)
    document = ready(harness, data)
    settled(harness)
    other = ready(harness, picture_pdf(("Another report.", ["green"])), "other.pdf")
    settled(harness)
    assert harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS).status_code == 204
    assert {row["document_id"] for row in vectors(harness)} == {other["id"]}
    with services(harness).db.connect() as conn:
        assert not conn.execute("SELECT 1 FROM document_figures WHERE document_id = ?", (document["id"],)).fetchone()
    before = harness.fake.image_inputs[MULTI]
    ready(harness, data)
    wait_for(lambda: len(vectors(harness)) == 3, message="the new copy's vectors")
    assert harness.fake.image_inputs[MULTI] == before + 2


def test_failed_picture_indexing_leaves_text_search_working(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    harness.fake.fail_images.add(MULTI)
    document = ready(harness, picture_pdf(*COLOURS))
    assert document["status"] == "ready"
    state = wait_for(lambda: (retrieval(harness)["problem"] and retrieval(harness)), message="a reported problem")
    assert not state["pixel_search"]
    message = last_answer(harness.ask(conversation(harness, document), "What does the survey say about the red marker buoy?"))
    assert message["status"] == "complete" and message["sources"] and not figures_in(message)


def test_a_model_that_cannot_match_pictures_with_words_is_not_used(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    harness.fake.pixel_blind.add(MULTI)  # accepts pictures, same vector for all: equal size, no shared space
    ready(harness, picture_pdf(*COLOURS))
    state = wait_for(lambda: (retrieval(harness)["problem"] and retrieval(harness)), message="the qualification result")
    assert "could not match" in state["problem"]
    assert not state["pixel_search"] and not vectors(harness)


# ------------------------------------------------------------------ switching

def _active(harness) -> tuple[str | None, str | None]:
    state = retrieval(harness)
    return state["active_text_model"], state["active_visual_model"]


def test_unified_cutover_is_atomic_and_going_back_reuses_what_was_built(harness, calibrated):
    document = ready(harness, picture_pdf(*COLOURS))
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    put(harness, retrieval_mode="text")
    assert _active(harness) == (NOMIC, None)
    harness.fake.fail_images.add(MULTI)
    put(harness, retrieval_mode="unified", embedding_model=MULTI)
    state = wait_for(lambda: (retrieval(harness)["problem"] and retrieval(harness)), message="the failed build")
    time.sleep(0.5)
    assert _active(harness) == (NOMIC, None), "neither half switches while the other cannot be built"
    assert harness.client.get(f"/api/documents/{document['id']}").json()["embedding_model"] == NOMIC
    assert state["chosen"] == "unified"

    harness.fake.fail_images.clear()
    put(harness, retrieval_mode="unified", embedding_model=MULTI)  # a settings change tries again at once
    wait_for(lambda: _active(harness) == (MULTI, MULTI), message="both halves")
    with services(harness).db.connect() as conn:
        modalities = {(row["modality"], row["model"]) for row in conn.execute("SELECT modality, model FROM embedding_spaces")}
        assert conn.execute("SELECT COUNT(*) FROM passage_archive").fetchone()[0] > 0
    assert {("passage", MULTI), ("image", MULTI), ("passage", NOMIC)} <= modalities

    nomic_before, pictures_before = harness.fake.text_inputs.get(NOMIC, 0), harness.fake.image_inputs[MULTI]
    put(harness, retrieval_mode="text", embedding_model=NOMIC)
    wait_for(lambda: _active(harness) == (NOMIC, None), message="the earlier configuration")
    assert harness.fake.text_inputs.get(NOMIC, 0) == nomic_before, "the earlier passage vectors are used again"
    put(harness, retrieval_mode="unified", embedding_model=MULTI)
    wait_for(lambda: _active(harness) == (MULTI, MULTI), message="unified again")
    assert harness.fake.image_inputs[MULTI] == pictures_before, "the earlier picture vectors are used again"


def test_a_replaced_model_under_the_same_name_is_not_trusted(harness, calibrated, monkeypatch):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    document = ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    old_space = vectors(harness)[0]["space_key"]
    new_digest = "d" * 64
    monkeypatch.setitem(providers.CALIBRATIONS, new_digest, Calibration(0.35, 0.2, 0.2, 0.9))
    harness.fake.fail_images.add(MULTI)
    next(model for model in harness.fake.models if model["name"] == MULTI)["digest"] = new_digest
    assert services(harness).pictures.usable() is None, "old vectors cannot be compared with the new weights"
    assert not retrieval(harness)["pixel_search"]
    harness.fake.fail_images.clear()
    services(harness).indexer.invalidate_models()
    settled(harness)
    spaces = {row["space_key"] for row in vectors(harness)}
    assert any(space != old_space for space in spaces)
    active = services(harness).pictures.usable()
    assert active == {"model": MULTI, "digest": new_digest}
    assert harness.client.get(f"/api/documents/{document['id']}").json()["status"] == "ready"


def test_vectors_of_another_size_form_another_space(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    small = harness.fake.add_multimodal_model("fake-multi-small:1b", "e" * 64)
    next(model for model in harness.fake.models if model["name"] == small)["test_dimension"] = 128
    ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    put(harness, retrieval_mode="specialized", visual_model=small)
    settled(harness, small)
    with services(harness).db.connect() as conn:
        sizes = {row["model"]: row["dimensions"] for row in conn.execute("SELECT model, dimensions FROM embedding_spaces WHERE modality='image'")}
    assert sizes == {MULTI: 256, small: 128}
    assert {len(row["embedding"]) for row in vectors(harness)} == {1024, 512}


# ------------------------------------------------------------------ ordinary chat

def test_a_related_picture_joins_an_ordinary_answer_without_being_shown_to_the_model(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    document = ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    message = last_answer(harness.ask(conversation(harness, document), "Describe the red marker buoy in the harbour."))
    shown = figures_in(message)
    assert [source["page"] for source in shown] == [1], "the red picture, and not the blue one"
    assert shown[0]["supporting"] and shown[0]["auto"] and not shown[0]["viewed"] and not shown[0]["cited"]
    assert shown[0]["found_by"] == "pixels" and shown[0]["rects"] and shown[0]["document_id"] == document["id"]
    prompt = harness.fake.answer_requests[-1]["messages"][-1]["content"]
    assert "Figure on page" not in prompt and "images" not in harness.fake.answer_requests[-1]["messages"][-1]
    assert shown[0]["n"] == len(message["sources"]) and f"[{shown[0]['n']}]" not in message["content"]
    # it is stored with the message and is there after a reload
    stored = harness.client.get(f"/api/conversations/{message and harness.client.get('/api/conversations').json()['conversations'][0]['id']}").json()
    assert figures_in(stored["messages"][-1]) == shown
    crop = harness.client.get(f"/api/documents/{document['id']}/pages/1/crop",
                              params={"rect": ",".join(map(str, shown[0]["rects"][0])), "size": 240})
    assert crop.status_code == 200 and crop.content.startswith(b"\x89PNG")


def test_nothing_unrelated_is_added(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    document = ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    chat = conversation(harness, document)
    for question in ("Summarize the instrument maintenance logs.",           # no picture is about this
                     "Who anchored the red marker buoy?",                    # a single fact
                     "Describe the red marker buoy, without any images."):   # declined
        message = last_answer(harness.ask(chat, question))
        assert not figures_in(message), question
    harness.fake.answer = "The attached documents do not cover this."
    message = last_answer(harness.ask(chat, "Describe the red marker buoy in the harbour."))
    assert not figures_in(message), "an answer that says the documents do not cover it gets no picture"


def test_a_picture_asked_for_that_does_not_exist_is_said_to_be_missing(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    harness.fake.add_vision_model()
    document = ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    message = last_answer(harness.ask(conversation(harness, document), "Show me a picture of a yellow submarine."))
    assert not figures_in(message)
    assert any(notice["code"] == "no_matching_figure" for notice in message["notices"])
    assert "No picture in the attached documents matches" in harness.fake.answer_requests[-1]["messages"][-1]["content"]


@pytest.mark.parametrize("question", ["Give me important images in this PDF",
                                     "Look through the whole document and find the key illustrations"])
def test_document_figure_overview_lists_real_regions_without_model_calls(harness, question):
    document = ready(harness, picture_pdf(*COLOURS))
    message = last_answer(harness.ask(conversation(harness, document), question))
    shown = figures_in(message)
    assert len({source["page"] for source in shown}) >= 2
    assert all(source["rects"] and not source["viewed"] for source in shown)
    assert harness.fake.chat_requests == []


def test_composite_caption_is_split_only_when_regions_match_the_layout():
    caption = "Figure 8: Sensor housing (left) and its calibration graph (right)."
    left = {"document_id": "d", "page": 2, "rect": [0, 0, 80, 80], "caption": caption, "text": caption}
    right = {**left, "rect": [100, 0, 180, 80]}
    split = figures.region_captions([right, left])
    assert split[0]["caption"] == "Its calibration graph"
    assert split[1]["caption"] == "Sensor housing"
    assert split[0]["text"] != split[1]["text"]


def test_a_requested_picture_is_found_by_pixels_and_examined(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    harness.fake.add_vision_model()
    document = ready(harness, picture_pdf(*COLOURS))
    settled(harness)
    message = last_answer(harness.ask(conversation(harness, document), "Show me the blue picture."))
    shown = figures_in(message)
    assert [source["page"] for source in shown] == [2]
    assert shown[0]["viewed"] and not shown[0].get("supporting") and shown[0]["found_by"] == "pixels"


def test_pictures_never_come_from_documents_outside_the_conversation(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    attached = ready(harness, picture_pdf(("Notes on the harbour buoy and its mooring.", ["blue"])), "attached.pdf")
    outside = ready(harness, picture_pdf(("The red marker buoy in the harbour.", ["red"])), "outside.pdf")
    settled(harness)
    message = last_answer(harness.ask(conversation(harness, attached), "Describe the red marker buoy in the harbour."))
    assert outside["id"] not in {source["document_id"] for source in message["sources"]}


def test_similar_pictures_are_listed_by_their_pixels_without_any_model(harness, calibrated, monkeypatch):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    first = ready(harness, picture_pdf(("First report.", ["red"]), ("Its second page.", ["blue"])), "one.pdf")
    settled(harness)
    app = services(harness)
    with app.db.connect() as conn:
        rect = json.loads(conn.execute("SELECT rect FROM document_figures WHERE document_id = ? AND page = 1", (first["id"],)).fetchone()[0])
    quote = {"kind": "figure", "document_id": first["id"], "page": 1, "rects": [rect], "text": ""}
    entered, release = threading.Event(), threading.Event()
    build = app.pictures.figures.build_images

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(20)
        return build(*args, **kwargs)

    def ask_similar(conversation_id):
        response = harness.post(f"/api/conversations/{conversation_id}/messages", {"content": "Find similar pictures.", "quote": quote})
        assert response.status_code == 200, response.text
        events = [json.loads(line) for line in response.iter_lines() if line]
        return last_answer([event for event in events if event["type"] != "title"])

    monkeypatch.setattr(app.pictures.figures, "build_images", blocked)
    try:
        second = ready(harness, picture_pdf(("Second report with its own marker.", ["red"])), "two.pdf")
        assert entered.wait(8)
        chat = conversation(harness, first, second)
        pending = ask_similar(chat)
        assert not figures_in(pending)
        assert "figures_index_pending" in {notice["code"] for notice in pending["notices"]}
        assert "still being prepared" in pending["content"]
    finally:
        release.set()
    settled(harness)
    asked_before = len(harness.fake.chat_requests)
    visuals = services(harness).chat._visuals
    original, rendered = visuals.region, []
    visuals.region = lambda *args, **kwargs: (rendered.append(args[3] if len(args) > 3 else kwargs.get("long_side")), original(*args, **kwargs))[1]
    message = ask_similar(chat)
    found = figures_in(message)
    assert [(source["document_id"], source["page"]) for source in found] == [(second["id"], 1)], \
        "the other red picture: not the selection itself, and not the blue one"
    assert found[0]["cited"] and found[0]["supporting"] and not found[0]["viewed"] and message["model"] is None
    assert f"[{found[0]['n']}]" in message["content"]
    assert len(harness.fake.chat_requests) == asked_before, "no model wrote or looked at anything"
    assert rendered[-1] == 512, "the query picture is prepared exactly like the indexed ones"


def test_a_removed_document_does_not_block_regenerating_an_answer_it_only_illustrated(harness, calibrated):
    harness.fake.add_multimodal_model(MULTI, DIGEST)
    text = ready(harness, picture_pdf(("The red marker buoy is anchored in the harbour and surveyed monthly.", [])), "text.pdf")
    pictures_only = ready(harness, picture_pdf(("Plate.", ["red"])), "plate.pdf")
    settled(harness)
    chat = conversation(harness, text, pictures_only)
    message = last_answer(harness.ask(chat, "Describe the red marker buoy in the harbour."))
    assert any(source.get("supporting") for source in message["sources"])
    plan = services(harness).chat.plan_retry(chat)
    cited = {source["document_id"] for source in message["sources"] if source["cited"]}
    if pictures_only["id"] not in cited:
        harness.client.delete(f"/api/documents/{pictures_only['id']}", headers=HEADERS)
        assert services(harness).chat.plan_retry(chat).from_seq == plan.from_seq


# ------------------------------------------------------------------ discovery

def test_named_figure_ignores_secondary_matches_with_no_subject_support():
    calibration = Calibration(0.75, 0.66, 0.66, 0.86)
    primary = {"document_id": "doc", "page": 1, "caption": "Thermal cycling plot",
               "named": 1.0, "pixels": .76, "score": 3.3, "numbered": False, "overlap": .4}
    distractor = {**primary, "page": 4, "caption": "Laboratory group portrait",
                  "named": 0.0, "pixels": .71, "score": 1.1}
    duplicate = {**primary, "pixels": .69, "score": 1.0}
    assert figures.select([primary, distractor, duplicate], "Show thermal cycling.", asked=True,
                          calibration=calibration) == [primary]


def test_subject_gallery_requires_independent_support_for_extra_figures():
    primary = _candidate(pixels=.83, named=.5, score=1.3, caption="Thermal cycling")
    distractor = _candidate(page=2, pixels=.79, named=.5, score=1.2, caption="Team meeting")
    supported = _candidate(page=3, pixels=.78, named=.5, score=1.1, caption_subject=True)
    question = "Find pictures depicting thermal cycling"
    assert figures.wants_subject_gallery(question)
    assert not figures.wants_subject_gallery(question + " and explain each")
    assert figures.select([primary, distractor, supported], question, asked=True,
                          calibration=Calibration(.75, .66, .66, .86)) == [primary, supported]


def test_different_charts_laid_out_alike_are_kept_but_a_repeated_picture_is_furniture():
    def at(page, content, area=0.18):
        return {"page": page, "rect": [110, 200, 485, 440], "caption": "", "kind": "image", "area": area, "content": content}

    charts = [at(3, "aa"), at(8, "bb"), at(9, "cc")]
    assert figures._without_repeats(charts) == charts
    assert figures._without_repeats([at(1, "same"), at(2, "same"), at(3, "same")]) == []
    assert figures._without_repeats([at(1, "a", 0.04), at(2, "b", 0.04), at(3, "c", 0.04)]) == [], "small and returning: furniture"


def test_wide_diagrams_are_listed_and_banners_and_shaded_text_are_not():
    base = {"caption": "", "area": 0.06, "text_share": 0.2}
    assert figures._keep({**base, "kind": "drawing", "aspect": 7.9, "strokes": 17})
    assert not figures._keep({**base, "kind": "drawing", "aspect": 14.0, "strokes": 17})
    assert not figures._keep({**base, "kind": "drawing", "aspect": 3.0, "strokes": 2})
    assert not figures._keep({**base, "kind": "image", "aspect": 9.6}), "a banner"
    assert not figures._keep({**base, "kind": "image", "aspect": 2.0, "text_share": 0.9, "caption": "Right: ..."}), "a caption box"
    assert figures._keep({**base, "kind": "page", "aspect": 1.4, "area": 1.0, "text_share": 0.0})


# ------------------------------------------------------------------ selection rules and settings

def _candidate(**values):
    base = {"document_id": "a", "page": 1, "pixels": 0.5, "overlap": 0.0, "near": None, "best_text": 0.8, "caption": "",
            "caption_score": 0.5, "numbered": False, "score": 1.0, "area": 0.1}
    return {**base, **values}


def test_selection_rules():
    calibration = Calibration(0.75, 0.66, 0.66, 0.86)
    strong = _candidate(pixels=0.78, score=3.0)
    supported = _candidate(pixels=0.70, near=0, overlap=0.4, caption="A", score=2.8, page=2)
    unsupported = _candidate(pixels=0.70, near=7, overlap=0.4, caption="A", score=2.7, page=3)
    weak = _candidate(pixels=0.6, score=2.0, page=4)
    ranked = [strong, supported, unsupported, weak]
    assert figures.select(ranked, "Explain the landing.", asked=False, calibration=calibration) == [strong, supported]
    assert figures.select(ranked, "When did it land?", asked=False, calibration=calibration) == []
    assert figures.select([weak], "Show me a picture of it.", asked=True, calibration=calibration) == []
    assert figures.select(ranked, "Explain the landing.", asked=False, calibration=None) == [], "no threshold: nothing unasked"
    captions_only = [_candidate(pixels=None, score=1.0)]
    assert figures.select(captions_only, "Show me a picture.", asked=True, calibration=calibration) == captions_only
    assert figures.select(captions_only, "Explain it.", asked=False, calibration=calibration) == []
    other = _candidate(document_id="b", pixels=0.68, score=-1.0)
    chosen = figures.select([strong, supported, unsupported, other], "Compare the pictures.", asked=True, calibration=calibration)
    assert other in chosen, "each document of a comparison keeps its best picture"


def test_configuration_choice(harness):
    multi = harness.fake.add_multimodal_model(MULTI, DIGEST)
    models = services(harness).ollama.list_models()
    assert pick_visual_model(models, Settings(), NOMIC).model == multi
    assert pick_visual_model(models, Settings(), NOMIC).mode == "specialized"
    assert pick_visual_model(models, Settings(), multi).mode == "unified"
    assert pick_visual_model(models, Settings(), NOMIC, calibrated=lambda _name: False).model is None
    assert pick_visual_model(models, Settings(retrieval_mode="text"), multi).model is None
    assert pick_visual_model(models, Settings(retrieval_mode="unified"), NOMIC).problem == "model_not_multimodal"
    assert pick_visual_model(models, Settings(retrieval_mode="specialized", visual_model=NOMIC), NOMIC).problem == "model_cannot_see"
    assert pick_visual_model(models, Settings(retrieval_mode="specialized", visual_model="gone:1b"), NOMIC).problem == "visual_model_missing"
    assert harness.client.put("/api/settings", json={"retrieval_mode": "everything"}, headers=HEADERS).status_code == 400


# ------------------------------------------------------------------ the research providers

FAKE_WORKER = '''
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    if request["inputs"][0] == "die":
        sys.exit(3)
    print("noise on stderr", file=sys.stderr, flush=True)
    size = 8 if request["op"] == "text" else 4
    print(json.dumps({"ok": True, "embeddings": [[1.0] * size for _ in request["inputs"]]}), flush=True)
'''


def _research(tmp_path, monkeypatch, memory: int = 8 << 30) -> ResearchEmbeddings:
    for folder in ("models--BAAI--bge-large-en-v1.5", "models--laion--CLIP-ViT-L-14-laion2B-s32B-b82K"):
        (tmp_path / "hub" / folder / "refs").mkdir(parents=True)
        (tmp_path / "hub" / folder / "refs" / "main").write_text("abc123")
        (tmp_path / "hub" / folder / "snapshots" / "abc123").mkdir(parents=True)
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER)
    monkeypatch.setattr("backend.product.research_embeddings.available_memory", lambda: memory)
    return ResearchEmbeddings(sys.executable, tmp_path / "hub", tmp_path / "tmp", command=[sys.executable, str(script)])


def test_research_providers_are_listed_only_when_they_could_run_and_never_chosen_automatically(tmp_path, monkeypatch):
    research = _research(tmp_path, monkeypatch)
    listed = research.list_models()
    assert {model.name for model in listed} == {BGE, OPENCLIP} and not research.running
    assert pick_embedding_model(listed, None) is None
    assert [model.name for model in listed if model.can_embed] == [BGE], "OpenCLIP never indexes passages"
    assert providers.embeds_images(next(model for model in listed if model.name == OPENCLIP))
    assert ResearchEmbeddings(tmp_path / "missing-python", tmp_path / "hub", tmp_path).list_models() == []
    try:
        assert len(research.embed(BGE, ["text"] * 20)) == 20
        assert len(research.embed(OPENCLIP, ["a query"])[0]) == 4, "picture queries use OpenCLIP's own text encoder"
        assert len(research.embed_images(OPENCLIP, ["aW1n"])) == 1
        with pytest.raises(OllamaError) as refused:
            research.embed_images(BGE, ["aW1n"])
        assert refused.value.status == 501
        with pytest.raises(OllamaError) as died:
            research.embed(BGE, ["die"])
        assert died.value.code == "model_error" and not research.running
        assert research.embed(BGE, ["again"]), "a fresh process is started after a failure"
    finally:
        research.close()
    assert not research.running


def test_research_providers_refuse_to_load_without_memory(tmp_path, monkeypatch):
    research = _research(tmp_path, monkeypatch, memory=500 << 20)
    with pytest.raises(OllamaError) as refused:
        research.embed(BGE, ["text"])
    assert refused.value.code == "insufficient_memory" and not research.running


def test_the_product_does_not_import_research_libraries():
    import subprocess
    code = ("import sys; import backend.product.server, backend.product.research_embeddings; "
            "bad=[m for m in ('torch','chromadb','open_clip','sentence_transformers') if m in sys.modules]; print(bad)")
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() == "[]"


# ------------------------------------------------------------------ migration

def test_upgrading_schema_seven_keeps_everything(tmp_path, monkeypatch):
    from backend.product import db as database_module

    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(database_module, "SCHEMA_VERSION", 7)
    old = Database(path)
    with old.transaction() as conn:
        conn.execute("INSERT INTO documents(id, sha256, filename, title, size_bytes, status, created_at, updated_at, embedding_model, "
                     "embedding_key, chunk_count) VALUES ('d1','s1','a.pdf','A',1,'ready',1,1,'nomic','k:4',1)")
        conn.execute("INSERT INTO chunks(document_id, ordinal, page, text, rects, embedding) VALUES ('d1',0,1,'hello','[]',x'0000803f')")
        conn.execute("INSERT INTO document_figures(document_id, ordinal, page, kind, rect, caption, context, area, embedding, embedding_model) "
                     "VALUES ('d1',0,1,'image','[0,0,1,1]','cap','ctx',0.1,x'00','m')")
        conn.execute("INSERT INTO conversations(id, title, created_at, updated_at) VALUES ('c1','t',1,1)")
        conn.execute("INSERT INTO messages(id, conversation_id, seq, role, content, status, sources, created_at) "
                     "VALUES ('m1','c1',1,'assistant','answer','complete','[{\"n\":1,\"kind\":\"figure\"}]',1)")
    def dump(db):
        with db.connect() as conn:
            return {table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table}")]
                    for table in ("documents", "chunks", "conversations", "messages")}
    before = dump(old)
    old.close()
    monkeypatch.setattr(database_module, "SCHEMA_VERSION", SCHEMA_VERSION)
    new = Database(path)
    assert dump(new) == before
    with new.connect() as conn:
        figure = conn.execute("SELECT * FROM document_figures").fetchone()
        assert figure["embedding"] == b"\x00" and figure["region_key"] == ""
        assert {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {
            "embedding_spaces", "figure_vectors", "passage_archive"}
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and not conn.execute("PRAGMA foreign_key_check").fetchall()
    new.close()
    backups = list((tmp_path / "backups").glob("old-schema7-*.sqlite3"))
    assert len(backups) == 1
    restored = sqlite3.connect(backups[0])
    assert restored.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0] == "7"
    assert not restored.execute("SELECT 1 FROM sqlite_master WHERE name='figure_vectors'").fetchone()
    restored.close()


def test_a_failed_upgrade_leaves_schema_seven_untouched(tmp_path, monkeypatch):
    from backend.product import db as database_module

    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(database_module, "SCHEMA_VERSION", 7)
    Database(path).close()
    monkeypatch.setattr(database_module, "SCHEMA_VERSION", 8)
    monkeypatch.setitem(database_module._MIGRATIONS, 8, database_module._MIGRATIONS[8] + "\nINSERT INTO no_such_table VALUES (1);")
    with pytest.raises(sqlite3.OperationalError):
        Database(path)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0] == "7"
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name IN ('figure_vectors','embedding_spaces','passage_archive')").fetchone()
    conn.close()
