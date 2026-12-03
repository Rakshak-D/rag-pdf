"""End-to-end API behaviour against a deterministic Ollama stand-in over real HTTP."""

from __future__ import annotations

import json
import sqlite3
import threading
import sys
import time

import pytest

from backend.product.chat import normalize_citations
from backend.product.retrieval import lexical_query
from tests.product.conftest import HEADERS, answer_events, pdf_bytes


MARS = ("The Curiosity rover landed in Gale Crater in August 2012. Its radioisotope power system supplied about 110 watts. "
        "The drilled rock was 4.2 billion years old and had been exposed at the surface for only 80 million years.")
HUBBLE = ("The Hubble Space Telescope orbits 340 miles above Earth. Astronauts serviced Hubble during five servicing missions "
          "launched on the Space Shuttle. Hubble is powered by solar arrays.")


# -- library --------------------------------------------------------------------
def test_fresh_install_starts_empty_and_reports_models(harness):
    assert harness.client.get("/api/documents").json() == {"documents": []}
    assert harness.client.get("/api/conversations").json() == {"conversations": []}
    status = harness.client.get("/api/status").json()
    assert status["ollama"]["reachable"] is True
    assert status["chat_model"]["name"] == "fake-chat:1b"
    assert status["embedding_model"]["name"] == "nomic-embed-text:latest"


def test_upload_indexes_automatically_and_deduplicates(harness):
    data = pdf_bytes(MARS, "A second page about the Sky Crane landing system.")
    document = harness.upload(data, "Mars Facts.pdf")
    assert document["status"] == "queued" and document["title"] == "Mars Facts"
    ready = harness.wait_document(document["id"])
    assert ready["status"] == "ready" and ready["page_count"] == 2 and ready["chunk_count"] >= 2
    assert ready["embedding_model"] == "nomic-embed-text:latest"
    again = harness.client.post("/api/documents", content=data, headers={**HEADERS, "Content-Type": "application/pdf", "X-Filename": "copy.pdf"})
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["document"]["id"] == document["id"]
    assert len(list(harness.config.library_dir.glob("*.pdf"))) == 1
    stored = next(harness.config.library_dir.glob("*.pdf"))
    assert stored.name != "Mars Facts.pdf"  # user names never reach the filesystem
    file = harness.client.get(f"/api/documents/{document['id']}/file")
    assert file.status_code == 200 and file.content == data and file.headers["content-type"] == "application/pdf"
    text = harness.client.get(f"/api/documents/{document['id']}/pages/1/text").json()
    assert "Gale Crater" in text["text"]


def test_upload_validation(harness):
    not_pdf = harness.client.post("/api/documents", content=b"hello", headers={**HEADERS, "Content-Type": "application/pdf"})
    assert not_pdf.status_code == 415
    empty = harness.client.post("/api/documents", content=b"", headers={**HEADERS, "Content-Type": "application/pdf"})
    assert empty.status_code == 400
    wrong_type = harness.client.post("/api/documents", content=b"%PDF-1.4", headers={**HEADERS, "Content-Type": "text/plain"})
    assert wrong_type.status_code == 415
    object.__setattr__(harness.config, "max_upload_bytes", 1000)
    big = harness.client.post("/api/documents", content=b"%PDF-1.4" + b"0" * 2000, headers={**HEADERS, "Content-Type": "application/pdf"})
    assert big.status_code == 413
    assert not list(harness.config.temp_dir.glob("upload-*"))  # rejected uploads leave nothing behind


def test_unreadable_pdf_fails_with_reason_and_can_be_removed(harness):
    document = harness.upload(b"%PDF-1.7\n" + b"\x00garbage" * 300, "broken.pdf")
    failed = harness.wait_document(document["id"])
    assert failed["status"] == "failed" and failed["error_code"] in {"unreadable_pdf", "empty_pdf"}
    assert harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS).status_code == 204
    assert not list(harness.config.library_dir.glob("*.pdf"))


def test_delete_removes_passages_from_search_index(harness):
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS)
    connection = sqlite3.connect(harness.config.database_path)
    assert connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'Curiosity'").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0


def test_rename_retry_cancel(harness):
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    renamed = harness.client.patch(f"/api/documents/{document['id']}", json={"title": "Curiosity"}, headers=HEADERS)
    assert renamed.json()["title"] == "Curiosity"
    assert harness.post(f"/api/documents/{document['id']}/retry").status_code == 409  # nothing to retry
    assert harness.client.patch(f"/api/documents/{document['id']}", json={"title": ""}, headers=HEADERS).status_code == 400


# -- conversations ----------------------------------------------------------------
def test_general_answer_is_labelled_and_persisted(harness):
    conversation = harness.post("/api/conversations").json()
    events = harness.ask(conversation["id"], "What is six times seven?")
    assert [event["type"] for event in events][:2] == ["accepted", "start"]
    done = events[-1]
    assert done["type"] == "done" and done["message"]["mode"] == "general" and done["message"]["sources"] == []
    system = harness.fake.answer_requests[-1]["messages"][0]["content"]
    assert "No documents are attached" in system
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert [m["role"] for m in stored["messages"]] == ["user", "assistant"]
    # The model names the conversation after the answer; the title is stored and sent on the same stream.
    assert harness.titles == [{"type": "title", "conversation_id": conversation["id"], "title": "Six Times Seven"}]
    assert stored["title"] == "Six Times Seven" and stored["title_source"] == "model"


def test_grounded_answer_cites_only_attached_documents(harness):
    mars = harness.wait_document(harness.upload(pdf_bytes(MARS), "mars.pdf")["id"])
    harness.wait_document(harness.upload(pdf_bytes(HUBBLE), "hubble.pdf")["id"])
    conversation = harness.post("/api/conversations", {"document_ids": [mars["id"]]}).json()
    events = harness.ask(conversation["id"], "How old was the drilled rock?")
    start = next(event for event in events if event["type"] == "start")
    assert start["mode"] == "documents"
    assert start["sources"] and {source["document_id"] for source in start["sources"]} == {mars["id"]}
    message = events[-1]["message"]
    assert message["mode"] == "documents" and "[1]" in message["content"]
    assert message["sources"][0]["cited"] is True and message["sources"][0]["page"] == 1
    assert message["sources"][0]["rects"]
    prompt = harness.fake.answer_requests[-1]["messages"][-1]["content"]
    assert "Hubble" not in prompt and "4.2 billion" in prompt


def test_comparison_gets_evidence_from_every_document(harness):
    mars = harness.wait_document(harness.upload(pdf_bytes(MARS), "mars.pdf")["id"])
    hubble = harness.wait_document(harness.upload(pdf_bytes(HUBBLE), "hubble.pdf")["id"])
    conversation = harness.post("/api/conversations", {"document_ids": [mars["id"], hubble["id"]]}).json()
    events = harness.ask(conversation["id"], "Compare how the rover and the telescope are powered")
    sources = next(event for event in events if event["type"] == "start")["sources"]
    assert {source["document_id"] for source in sources} == {mars["id"], hubble["id"]}


def test_no_ungrounded_answer_when_attached_documents_are_not_ready(harness):
    harness.fake.embed_delay = 2.0
    document = harness.upload(pdf_bytes(MARS))
    conversation = harness.post("/api/conversations", {"document_ids": [document["id"]]}).json()
    calls_before = len(harness.fake.chat_requests)
    events = harness.ask(conversation["id"], "How old was the rock?")
    message = events[-1]["message"]
    assert message["mode"] == "documents" and message["sources"] == []
    assert "can't answer from the attached documents yet" in message["content"]
    assert {"code": "no_searchable_documents"} in message["notices"]
    assert len(harness.fake.chat_requests) == calls_before  # the model was not asked to improvise


def test_ollama_errors_are_reported_and_retry_works(harness):
    conversation = harness.post("/api/conversations").json()
    harness.fake.fail_chat = "model requires more system memory (9.1 GiB) than is available (4.2 GiB)"
    events = harness.ask(conversation["id"], "Hello?")
    assert events[-1]["type"] == "error" and events[-1]["code"] == "insufficient_memory"
    harness.fake.fail_chat = None
    with harness.client.stream("POST", f"/api/conversations/{conversation['id']}/retry", json={}, headers=HEADERS) as response:
        retried = [json.loads(line) for line in response.iter_lines() if line]
    assert retried[-1]["type"] == "done"
    messages = harness.client.get(f"/api/conversations/{conversation['id']}").json()["messages"]
    assert [m["status"] for m in messages] == ["complete", "complete"]


def test_missing_chat_model_is_explained(harness):
    harness.client.put("/api/settings", json={"chat_model": "not-installed:7b"}, headers=HEADERS)
    conversation = harness.post("/api/conversations").json()
    events = harness.ask(conversation["id"], "Hi")
    assert events[-1]["type"] == "error" and events[-1]["code"] == "chat_model_missing"


def test_stopping_cancels_generation_and_keeps_partial_answer(live_server):
    import httpx

    base, fake = live_server
    fake.token_delay = 0.05
    fake.answer = " ".join(f"word{i}" for i in range(200))
    with httpx.Client(base_url=base, headers=HEADERS, timeout=30) as client:
        conversation = client.post("/api/conversations", json={}).json()
        received = 0
        with client.stream("POST", f"/api/conversations/{conversation['id']}/messages", json={"content": "Write a lot"}) as response:
            for line in response.iter_lines():
                if line and json.loads(line)["type"] == "delta":
                    received += 1
                    if received == 5:
                        break  # the browser goes away (Stop button) mid-answer
    with httpx.Client(base_url=base, headers=HEADERS, timeout=30) as client:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            messages = client.get(f"/api/conversations/{conversation['id']}").json()["messages"]
            if messages[-1]["status"] != "streaming":
                break
            time.sleep(0.1)
    assert messages[-1]["status"] == "stopped"
    assert messages[-1]["content"].startswith("word0") and len(messages[-1]["content"].split()) < 200
    deadline = time.monotonic() + 5
    while fake.cancelled_streams == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert fake.cancelled_streams >= 1  # the disconnect reached the model server, so generation stopped


def test_conversation_documents_and_lifecycle(harness):
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    conversation = harness.post("/api/conversations").json()
    updated = harness.client.put(f"/api/conversations/{conversation['id']}/documents", json={"document_ids": [document["id"]]}, headers=HEADERS)
    assert [doc["id"] for doc in updated.json()["documents"]] == [document["id"]]
    bad = harness.client.put(f"/api/conversations/{conversation['id']}/documents", json={"document_ids": ["0" * 24]}, headers=HEADERS)
    assert bad.status_code == 404
    renamed = harness.client.patch(f"/api/conversations/{conversation['id']}", json={"title": "Rover notes"}, headers=HEADERS)
    assert renamed.json()["title"] == "Rover notes"
    # Removing the document detaches it but keeps the conversation.
    harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS)
    assert harness.client.get(f"/api/conversations/{conversation['id']}").json()["documents"] == []
    assert harness.client.delete(f"/api/conversations/{conversation['id']}", headers=HEADERS).status_code == 204
    assert harness.client.get(f"/api/conversations/{conversation['id']}").status_code == 404


def test_question_validation(harness):
    conversation = harness.post("/api/conversations").json()
    assert harness.post(f"/api/conversations/{conversation['id']}/messages", {"content": "  "}).status_code == 400
    assert harness.post(f"/api/conversations/{conversation['id']}/messages", {"content": "x" * 9000}).status_code == 400
    assert harness.post("/api/conversations/ffffffffffffffffffff/messages", {"content": "hi"}).status_code == 404


# -- models and resilience -----------------------------------------------------------
def test_documents_wait_for_the_embedding_model_then_resume(harness):
    embedder = harness.fake.models.pop()
    document = harness.upload(pdf_bytes(MARS))
    waiting = harness.wait_document(document["id"], statuses=("queued",), timeout=10)
    deadline = time.monotonic() + 10
    while waiting["error_code"] is None and time.monotonic() < deadline:
        waiting = harness.client.get(f"/api/documents/{document['id']}").json()
        time.sleep(0.05)
    assert waiting["status"] == "queued" and waiting["error_code"] == "embedding_model_unavailable"
    harness.fake.models.append(embedder)
    services = harness.app.app.state.services
    services.indexer.invalidate_models()
    with services.db.transaction() as conn:  # skip the retry back-off in the test
        conn.execute("UPDATE documents SET updated_at = 0")
    assert harness.wait_document(document["id"])["status"] == "ready"


def test_changing_the_embedding_model_reindexes(harness):
    harness.fake.models.append({"name": "other-embed:latest", "model": "other-embed:latest", "size": 1, "details": {},
                                "digest": "b" * 64, "capabilities": ["embedding"]})
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    assert document["embedding_model"] == "nomic-embed-text:latest"
    harness.fake.fail_embed_models.add("other-embed:latest")
    before = harness.fake.embed_calls
    harness.client.put("/api/settings", json={"embedding_model": "other-embed:latest"}, headers=HEADERS)
    deadline = time.monotonic() + 10
    while harness.fake.embed_calls == before and time.monotonic() < deadline:
        time.sleep(0.05)
    assert harness.fake.embed_calls > before
    preserved = harness.client.get(f"/api/documents/{document['id']}").json()
    assert preserved["status"] == "ready" and preserved["embedding_model"] == "nomic-embed-text:latest"
    assert harness.client.get("/api/search", params={"q": "Curiosity"}).json()["semantic"]
    harness.fake.fail_embed_models.clear()
    harness.app.app.state.services.indexer.invalidate_models()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        document = harness.client.get(f"/api/documents/{document['id']}").json()
        if document["embedding_model"] == "other-embed:latest" and document["status"] == "ready":
            break
        time.sleep(0.05)
    assert document["embedding_model"] == "other-embed:latest"


def test_retagged_embedder_does_not_search_old_same_dimension_vectors(harness):
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    services = harness.app.app.state.services
    services.indexer.stop()
    model = document["embedding_model"]
    retriever = services.retriever
    assert any(hit.dense is not None for hit in retriever.search(["Curiosity"], [document], model, 8))
    entry = next(item for item in harness.fake.models if item["name"] == model)
    entry["digest"] = "c" * 64
    hits = retriever.search(["Curiosity"], [document], model, 8)
    assert hits and all(hit.dense is None for hit in hits)


def test_staged_rebuild_survives_worker_restart_without_partial_cutover(harness):
    import threading

    from backend.product.indexer import Indexer

    first = harness.wait_document(harness.upload(pdf_bytes(MARS), "mars.pdf")["id"])
    second = harness.wait_document(harness.upload(pdf_bytes(HUBBLE), "hubble.pdf")["id"])
    services = harness.app.app.state.services
    services.indexer.stop()
    backup_model = first["embedding_model"]
    target = "embeddinggemma-2:740m"
    harness.fake.models.append({"name": target, "digest": "e" * 64, "capabilities": ["embedding"], "test_dimension": 16})
    services.settings.update({"embedding_model": target})

    def worker():
        return Indexer(services.db, harness.config, services.ollama, services.settings)

    before_restart = worker()
    before_restart._embed(first["id"], threading.Event(), rebuild=True)
    with services.db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM staged_embeddings").fetchone()[0] == first["chunk_count"]
        assert {row[0] for row in conn.execute("SELECT embedding_model FROM documents")} == {backup_model}
    stopped = threading.Event()
    stopped.set()
    before_restart._embed(second["id"], stopped, rebuild=True)
    assert harness.client.get("/api/search", params={"q": "Curiosity"}).json()["semantic"]

    after_restart = worker()
    assert after_restart._embedder() == target
    assert after_restart._next() == (second["id"], "reembed")
    after_restart._embed(second["id"], threading.Event(), rebuild=True)
    with services.db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM staged_embeddings").fetchone()[0] == 0
        installed = conn.execute("SELECT DISTINCT embedding_model, embedding_key FROM documents").fetchall()
        assert len(installed) == 1 and installed[0]["embedding_model"] == target
        assert installed[0]["embedding_key"].endswith(":16")
        assert {row[0] for row in conn.execute("SELECT DISTINCT length(embedding) FROM chunks")} == {16 * 4}
    assert harness.client.get("/api/search", params={"q": "Curiosity"}).json()["semantic"]


def test_reinstalling_an_old_model_does_not_steal_an_empty_library_cutover(harness):
    first = harness.wait_document(harness.upload(pdf_bytes(MARS), "mars.pdf")["id"])
    assert harness.client.delete(f"/api/documents/{first['id']}", headers=HEADERS).status_code == 204
    old = next(model for model in harness.fake.models if model["name"] == first["embedding_model"])
    harness.fake.models.remove(old)
    target = "other-embed:latest"
    harness.fake.models.append({"name": target, "digest": "b" * 64, "capabilities": ["embedding"]})
    harness.client.put("/api/settings", json={"embedding_model": target}, headers=HEADERS).raise_for_status()
    second = harness.wait_document(harness.upload(pdf_bytes(HUBBLE), "hubble.pdf")["id"])
    assert second["embedding_model"] == target
    harness.fake.models.append(old)
    result = harness.client.get("/api/search", params={"q": "Hubble"}).json()
    assert result["semantic"] and result["passages"][0]["document_id"] == second["id"]


def test_model_install_streams_progress(harness):
    with harness.client.stream("POST", "/api/models/pull", json={"name": "new-model:2b"}, headers=HEADERS) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]
    assert events[-1] == {"type": "done", "name": "new-model:2b"}
    assert any(event.get("completed") == 50 for event in events)
    assert harness.post("/api/models/pull", {"name": "bad name; rm"}).status_code == 400


def test_settings_validation(harness):
    assert harness.client.put("/api/settings", json={"temperature": 9}, headers=HEADERS).status_code == 400
    assert harness.client.put("/api/settings", json={"unknown": 1}, headers=HEADERS).status_code == 400
    assert harness.client.put("/api/settings", json={"keep_alive": "5m; rm"}, headers=HEADERS).status_code == 400
    assert harness.client.put("/api/settings", json={"context_window": 4096}, headers=HEADERS).json()["context_window"] == 4096


def test_concurrent_questions_are_all_answered(harness):
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    conversations = [harness.post("/api/conversations", {"document_ids": [document["id"]]}).json() for _ in range(3)]
    results: dict[str, str] = {}

    def run(conversation_id: str) -> None:
        results[conversation_id] = harness.ask(conversation_id, "How much power?")[-1]["type"]

    threads = [threading.Thread(target=run, args=(c["id"],)) for c in conversations]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(results.values()) == ["done", "done", "done"]


# -- security boundary ---------------------------------------------------------------
def test_boundary_rejects_foreign_pages_and_rebinding(harness):
    client = harness.client
    assert client.get("/api/status", headers={"Host": "attacker.example"}).status_code == 421
    assert client.get("/api/status", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/status", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/conversations", json={}).status_code == 403  # no client header
    assert client.post("/api/conversations", json={}, headers={**HEADERS, "Origin": "http://127.0.0.1:5173"}).status_code == 201
    response = client.get("/api/health")
    assert response.headers["x-frame-options"] == "DENY" and response.headers["cache-control"] == "no-store"


def test_unknown_api_paths_and_traversal_do_not_leak_files(harness):
    assert harness.client.get("/api/nope").status_code in {404, 405}
    assert harness.client.get("/../../backend/product/config.py").status_code in {404, 503}
    leaked = harness.client.get("/api/documents/../../etc/file")  # clients normalise this to /etc/file
    assert leaked.status_code in {404, 503} and b"root:" not in leaked.content


# -- pure helpers --------------------------------------------------------------------
def test_citation_normalization():
    assert normalize_citations("A [1, 2] B [3-4] C [9]", 4) == ("A [1][2] B [3][4] C ", [1, 2, 3, 4])
    assert normalize_citations("[1] Leading marker fact [1].", 2)[0] == "Leading marker fact [1]."
    assert normalize_citations("Fullwidth【2】", 2) == ("Fullwidth[2]", [2])


def test_lexical_query_neutralises_fts_syntax():
    expression = lexical_query('rover" OR NEAR(power) * -drill')
    assert expression is not None and all(part.startswith('"') and part.endswith('"') for part in expression.split(" OR "))
    assert lexical_query("the and of") is None


def test_deleting_a_conversation_while_it_answers_is_clean(live_server):
    import httpx

    base, fake = live_server
    fake.token_delay = 0.05
    fake.answer = " ".join(f"w{i}" for i in range(100))
    with httpx.Client(base_url=base, headers=HEADERS, timeout=30) as client:
        conversation = client.post("/api/conversations", json={}).json()
        with client.stream("POST", f"/api/conversations/{conversation['id']}/messages", json={"content": "Long"}) as response:
            for line in response.iter_lines():
                if line and json.loads(line)["type"] == "delta":
                    assert client.delete(f"/api/conversations/{conversation['id']}").status_code == 204
                    break
        time.sleep(0.5)
        assert client.get(f"/api/conversations/{conversation['id']}").status_code == 404
        assert client.get("/api/health").status_code == 200


def test_answer_deadline_stops_generation_keeps_partial_text_and_frees_the_slot(tmp_path):
    from backend.product.config import AppConfig
    from backend.product.server import create_app
    from starlette.testclient import TestClient
    from tests.support.fake_ollama import running_fake_ollama

    with running_fake_ollama() as (fake, url):
        config = AppConfig.from_environment(
            {}, library_dir=tmp_path / "library", state_dir=tmp_path / "state", temp_dir=tmp_path / "tmp",
            frontend_dist=tmp_path / "dist", ollama_url=url, answer_timeout_seconds=1,
        )
        with TestClient(create_app(config), base_url="http://127.0.0.1:5173") as client:
            fake.token_delay = 0.05
            fake.answer = " ".join(f"word{i}" for i in range(200))  # about 10 s of tokens
            conversation = client.post("/api/conversations", json={}, headers=HEADERS).json()
            started = time.monotonic()
            with client.stream("POST", f"/api/conversations/{conversation['id']}/messages",
                               json={"content": "Write a lot"}, headers=HEADERS) as response:
                events = [json.loads(line) for line in response.iter_lines() if line]
            assert time.monotonic() - started < 6
            error = events[-1]
            assert error["type"] == "error" and error["code"] == "answer_timeout"
            assert "1 minute" in error["message"]
            stored = client.get(f"/api/conversations/{conversation['id']}").json()["messages"][-1]
            assert stored["status"] == "failed" and stored["error_code"] == "answer_timeout"
            assert stored["content"].startswith("word0") and len(stored["content"].split()) < 200
            deadline = time.monotonic() + 5
            while fake.cancelled_streams == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert fake.cancelled_streams >= 1  # the model server saw the stream close
            fake.token_delay = 0.0
            fake.answer = "Short answer."
            with client.stream("POST", f"/api/conversations/{conversation['id']}/messages",
                               json={"content": "Again"}, headers=HEADERS) as response:
                again = answer_events([json.loads(line) for line in response.iter_lines() if line])
            assert again[-1]["type"] == "done"  # both generation slots were released


def test_answer_timeout_setting_is_validated():
    from backend.product.config import AppConfig, ConfigurationError

    assert AppConfig.from_environment({"RAG_PDF_ANSWER_TIMEOUT": "90"}).answer_timeout_seconds == 90
    for raw in ("0", "-5", "abc", "999999"):
        with pytest.raises(ConfigurationError):
            AppConfig.from_environment({"RAG_PDF_ANSWER_TIMEOUT": raw})


def test_retrieval_never_returns_passages_outside_the_attached_documents(harness):
    import numpy as np

    mars = harness.wait_document(harness.upload(pdf_bytes(MARS), "mars.pdf")["id"])
    hubble = harness.wait_document(harness.upload(pdf_bytes(HUBBLE), "hubble.pdf")["id"])
    services = harness.app.app.state.services
    retriever = services.retriever
    with services.db.connect() as conn:
        hubble_ids = [row["id"] for row in conn.execute("SELECT id FROM chunks WHERE document_id = ?", (hubble["id"],))]
        identity = conn.execute("SELECT embedding_key FROM documents WHERE id=?", (mars["id"],)).fetchone()[0]
    model = mars["embedding_model"]
    # Poison the Mars cache entry with Hubble's passage ids.
    from tests.support.fake_ollama import DIM as dimension
    poisoned = (np.asarray(hubble_ids, dtype=np.int64), np.ones((len(hubble_ids), dimension), dtype=np.float32))
    retriever._cache[(mars["id"], identity, float(mars["indexed_at"]))] = poisoned
    hits = retriever.search(["How was the telescope serviced, and how much power did the rover have?"], [mars], model, 8)
    assert hits and {hit.document_id for hit in hits} == {mars["id"]}


def test_delete_and_reupload_of_the_same_pdf_keep_file_and_row_consistent(harness):
    data = pdf_bytes(MARS)
    for _ in range(3):
        document = harness.wait_document(harness.upload(data)["id"])
        assert harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS).status_code == 204
    document = harness.wait_document(harness.upload(data)["id"])
    assert harness.client.get(f"/api/documents/{document['id']}/file").status_code == 200
    stored = list(harness.config.library_dir.iterdir())
    assert len(stored) == 1


def test_startup_removes_only_unreferenced_library_files(tmp_path):
    from backend.product.config import AppConfig
    from backend.product.server import create_app
    from starlette.testclient import TestClient
    from tests.support.fake_ollama import running_fake_ollama

    library = tmp_path / "library"
    library.mkdir()
    orphan = library / ("ab" * 32 + ".pdf")
    orphan.write_bytes(b"%PDF-1.4 left behind")
    personal = library / "my notes.pdf"
    personal.write_bytes(b"%PDF-1.4 not ours")
    with running_fake_ollama() as (_fake, url):
        config = AppConfig.from_environment({}, library_dir=library, state_dir=tmp_path / "state", temp_dir=tmp_path / "tmp",
                                            frontend_dist=tmp_path / "dist", ollama_url=url)
        with TestClient(create_app(config), base_url="http://127.0.0.1:5173") as client:
            kept = client.post("/api/documents", content=pdf_bytes(MARS),
                               headers={**HEADERS, "Content-Type": "application/pdf", "X-Filename": "m.pdf"}).json()["document"]
        with TestClient(create_app(config), base_url="http://127.0.0.1:5173"):
            pass
    assert not orphan.exists() and personal.exists()
    with sqlite3.connect(config.database_path) as conn:
        sha = conn.execute("SELECT sha256 FROM documents WHERE id = ?", (kept["id"],)).fetchone()[0]
    assert (library / f"{sha}.pdf").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Ctrl+Break delivery is Windows-specific")
@pytest.mark.parametrize("entrypoint", [
    ["-m", "backend.product"],
    ["scripts/start_local_app.py", "--no-browser"],
])
def test_shutdown_while_answering_exits_cleanly_and_keeps_the_partial_answer(tmp_path, entrypoint):
    import os
    import signal
    import socket
    import subprocess

    import httpx

    from tests.support.fake_ollama import running_fake_ollama

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with running_fake_ollama() as (fake, url):
        fake.token_delay = 0.05
        fake.answer = " ".join(f"word{i}" for i in range(400))
        env = dict(os.environ, RAG_PDF_PORT=str(port), RAG_PDF_OLLAMA_URL=url, RAG_PDF_LIBRARY_DIR=str(tmp_path / "library"),
                   RAG_PDF_STATE_DIR=str(tmp_path / "state"), RAG_PDF_TEMP_DIR=str(tmp_path / "tmp"),
                   RAG_PDF_FRONTEND_DIST=str(tmp_path / "dist"))
        server = subprocess.Popen([sys.executable, *entrypoint], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    if httpx.get(f"{base}/api/health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            with httpx.Client(base_url=base, headers=HEADERS, timeout=30) as client:
                conversation = client.post("/api/conversations", json={}).json()
                deltas = 0
                with client.stream("POST", f"/api/conversations/{conversation['id']}/messages",
                                   json={"content": "Write a lot"}) as response:
                    for line in response.iter_lines():
                        if line and json.loads(line)["type"] == "delta":
                            deltas += 1
                            if deltas == 10:
                                started = time.monotonic()
                                os.kill(server.pid, signal.CTRL_BREAK_EVENT)
                    # the stream ends promptly instead of running on until a forced cancel
                assert time.monotonic() - started < 5
            code = server.wait(timeout=15)
        finally:
            if server.poll() is None:
                server.kill()
        stderr = server.stderr.read().decode(errors="replace")
        assert code == 0, stderr
        assert "Traceback" not in stderr, stderr
    with sqlite3.connect(tmp_path / "state" / "rag-pdf.sqlite3") as db:
        status, content = db.execute("SELECT status, content FROM messages WHERE role = 'assistant'").fetchone()
    assert status == "stopped" and content.startswith("word0") and len(content.split()) < 400


def test_empty_library_worker_does_not_query_ollama(harness, monkeypatch):
    from backend.product.server import build_services

    services = build_services(harness.config)
    calls = []
    get = services.ollama._get

    def record(path, *args, **kwargs):
        calls.append(path)
        return get(path, *args, **kwargs)

    monkeypatch.setattr(services.ollama, "_get", record)
    # Run exactly one worker iteration, exiting at the idle wait.
    monkeypatch.setattr(services.indexer._wake, "wait", lambda **_: services.indexer.stop())
    services.indexer._run()
    assert calls == []


def test_comparison_budget_prefers_another_page_from_the_same_document():
    from backend.product.retrieval import Hit, balance

    hits = [Hit(index, doc, doc, page, f"Passage {index}", [], 1.0) for index, (doc, page) in enumerate(
        [("one", 4), ("two", 2), ("one", 4), ("two", 2), ("one", 1), ("two", 9)]
    )]
    assert [hit.chunk_id for hit in balance(hits, 4, 2, diverse_pages=True)] == [0, 1, 4, 5]
    assert [hit.chunk_id for hit in balance(hits[:4], 4, 2, diverse_pages=True)] == [0, 1, 2, 3]
    assert [hit.chunk_id for hit in balance(hits, 4, 2)] == [0, 1, 2, 3]


def test_line_leading_excerpt_labels_are_removed_and_citations_recounted():
    text = "Landed in 2012 [3].\n[1] At launch it supplied 110 W [1].\n- [2] Plutonium heat.\n\n[4] Echo only."
    cleaned, cited = normalize_citations(text, 4)
    assert cleaned == "Landed in 2012 [3].\nAt launch it supplied 110 W [1].\n- Plutonium heat.\n\nEcho only."
    assert cited == [3, 1]


def test_abstention_is_recognised_only_for_short_not_covered_answers():
    from backend.product.chat import is_abstention

    assert is_abstention("The attached documents do not cover what the population of Tokyo is.")
    assert is_abstention("There is no information about Tokyo in these documents.")
    assert not is_abstention("Tokyo has about 14 million people.")
    assert not is_abstention("The documents do not mention it. " + "Unsupported claim. " * 40)


def test_uncited_abstention_gets_a_neutral_notice(harness):
    document = harness.wait_document(harness.upload(pdf_bytes(MARS))["id"])
    conversation = harness.post("/api/conversations", {"document_ids": [document["id"]]}).json()
    harness.fake.answer = "The attached documents do not cover the population of Tokyo."
    notices = {notice["code"] for notice in harness.ask(conversation["id"], "What is the population of Tokyo?")[-1]["message"]["notices"]}
    assert "not_covered" in notices and "no_citations" not in notices
    harness.fake.answer = "Tokyo has about 14 million people."
    notices = {notice["code"] for notice in harness.ask(conversation["id"], "And Osaka?")[-1]["message"]["notices"]}
    assert "no_citations" in notices


def test_titles_from_file_names_read_naturally():
    from backend.product.library import title_from_filename

    assert title_from_filename("mars-science-laboratory.pdf") == "Mars science laboratory"
    assert title_from_filename("2024-annual-report.pdf") == "2024 annual report"
    assert title_from_filename("Orbit_Field_Notes.pdf") == "Orbit Field Notes"
    assert title_from_filename("COVID-19 report.pdf") == "COVID-19 report"
    assert title_from_filename("iPhone-guide.pdf") == "iPhone guide"

def test_balanced_retrieval_keeps_identical_passages_from_distinct_sources():
    from backend.product.retrieval import Hit, balance

    def hit(chunk, doc, page):
        return Hit(chunk, doc, doc, page, "The sample was stored at 4 C.", [], 1.0)

    shown = balance([hit(1, "a", 1), hit(2, "a", 2), hit(3, "b", 3)], 3, 2)
    assert [(item.document_id, item.page) for item in shown] == [("a", 1), ("b", 3)]
