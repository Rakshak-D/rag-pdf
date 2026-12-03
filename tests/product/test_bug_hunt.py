"""Regressions for the defects in docs/product/BUG-HUNT.md. Each test is named for its ledger entry."""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

import httpx
import pytest

from tests.product.conftest import HEADERS, pdf_bytes
from tests.support.fake_ollama import running_fake_ollama
from tests.product.test_reliability import report
from tests.product.test_visuals import picture, upload


# -- BH-01: an edit or regeneration that does not succeed changes nothing ----------------
def conversation_with_answer(harness, question="What is the mass?", documents=None):
    documents = [report(harness)] if documents is None else documents
    conversation = harness.post("/api/conversations", {"document_ids": [d["id"] for d in documents]}).json()
    events = harness.ask(conversation["id"], question)
    assert events[-1]["type"] == "done", events[-1]
    return conversation["id"], documents


def stored(harness, conversation_id):
    """Everything a replacement could damage: the rows with their wording, state and evidence."""
    value = harness.client.get(f"/api/conversations/{conversation_id}").json()
    return [{key: message.get(key) for key in ("id", "role", "content", "status", "sources", "scope", "quote", "model", "notices")}
            for message in value["messages"]]


def replace(harness, conversation_id, path, body=None):
    """POST an edit or retry; returns (status, events or the error body)."""
    with harness.client.stream("POST", f"/api/conversations/{conversation_id}/{path}", json=body or {}, headers=HEADERS) as response:
        if response.status_code != 200:
            return response.status_code, json.loads(response.read())
        return 200, [json.loads(line) for line in response.iter_lines() if line]


def user_id(harness, conversation_id, index=0):
    return [m["id"] for m in stored(harness, conversation_id) if m["role"] == "user"][index]


@pytest.mark.parametrize("content", ["x" * 9000, "bad \x00 character"])
def test_bh01_a_rejected_edit_keeps_the_exchange(harness, content):
    conversation, _ = conversation_with_answer(harness)
    before = stored(harness, conversation)
    status, body = replace(harness, conversation, f"messages/{user_id(harness, conversation)}/edit", {"content": content})
    assert status == 400 and body["error"]["code"] == "question_invalid", body
    assert stored(harness, conversation) == before


def test_bh01_a_rejected_edit_of_an_earlier_question_keeps_every_later_one(harness):
    conversation, _ = conversation_with_answer(harness)
    harness.ask(conversation, "What are the methods?")
    before = stored(harness, conversation)
    status, _body = replace(harness, conversation, f"messages/{user_id(harness, conversation)}/edit", {"content": "y" * 9000})
    assert status == 400 and stored(harness, conversation) == before and len(before) == 4


@pytest.mark.parametrize("path", ["retry", "edit"])
def test_bh01_a_removed_document_refuses_the_replacement(harness, path):
    document = upload(harness)
    conversation = harness.post("/api/conversations", {"document_ids": [document["id"]]}).json()["id"]
    quote = {"kind": "figure", "document_id": document["id"], "page": 1, "text": "", "rects": [picture(harness, document["id"])["rect"]]}
    harness.fake.add_vision_model()
    with harness.client.stream("POST", f"/api/conversations/{conversation}/messages",
                               json={"content": "Explain this figure.", "quote": quote}, headers=HEADERS) as response:
        assert [json.loads(line) for line in response.iter_lines() if line][-1]["type"] in {"done", "title"}
    assert harness.client.delete(f"/api/documents/{document['id']}", headers=HEADERS).status_code in {200, 204}
    before = stored(harness, conversation)
    assert len(before) == 2
    target = "retry" if path == "retry" else f"messages/{user_id(harness, conversation)}/edit"
    status, body = replace(harness, conversation, target, {"content": "Explain it again."})
    assert status in {404, 409}, body
    assert stored(harness, conversation) == before


def test_bh01_regenerating_after_the_only_document_went_does_not_become_a_general_answer(harness):
    conversation, documents = conversation_with_answer(harness)
    harness.client.delete(f"/api/documents/{documents[0]['id']}", headers=HEADERS)
    before = stored(harness, conversation)
    status, body = replace(harness, conversation, "retry")
    assert status == 409 and body["error"]["code"] == "evidence_unavailable", body
    assert stored(harness, conversation) == before


def test_bh01_an_invalid_figure_area_refuses_the_replacement(harness):
    document = upload(harness)
    conversation = harness.post("/api/conversations", {"document_ids": [document["id"]]}).json()["id"]
    harness.fake.add_vision_model()
    quote = {"kind": "figure", "document_id": document["id"], "page": 1, "text": "", "rects": [picture(harness, document["id"])["rect"]]}
    with harness.client.stream("POST", f"/api/conversations/{conversation}/messages",
                               json={"content": "Explain this figure.", "quote": quote}, headers=HEADERS) as response:
        list(response.iter_lines())
    # The stored area no longer fits the page (as after the file behind it changed).
    broken = {**quote, "rects": [[5000, 5000, 6000, 6000]]}
    with harness.app.app_state.services.db.transaction() as conn:
        conn.execute("UPDATE messages SET quote = ? WHERE conversation_id = ? AND role = 'user'", (json.dumps(broken), conversation))
    before = stored(harness, conversation)
    status, _body = replace(harness, conversation, "retry")
    assert status >= 400 and stored(harness, conversation) == before


@pytest.mark.parametrize("failure", ["model_error", "empty_answer", "no_model"])
@pytest.mark.parametrize("path", ["retry", "edit"])
def test_bh01_a_model_failure_keeps_the_previous_answer(harness, path, failure):
    conversation, _ = conversation_with_answer(harness)
    before = stored(harness, conversation)
    if failure == "model_error":
        harness.fake.fail_chat = "out of memory"
    elif failure == "empty_answer":
        harness.fake.answer = " "
    else:
        harness.fake.models = [m for m in harness.fake.models if "completion" not in m["capabilities"]]
    target = "retry" if path == "retry" else f"messages/{user_id(harness, conversation)}/edit"
    status, events = replace(harness, conversation, target, {"content": "What is the launch date?"})
    assert status == 200 and events[-1]["type"] == "error", events
    assert events[-1]["kept"] is True
    assert stored(harness, conversation) == before


@pytest.mark.parametrize("path", ["retry", "edit"])
def test_bh01_a_successful_replacement_leaves_exactly_one_exchange(harness, path):
    conversation, _ = conversation_with_answer(harness)
    harness.ask(conversation, "What are the methods?")
    before = stored(harness, conversation)
    harness.fake.answer = "A different answer [1]"
    if path == "retry":
        status, events = replace(harness, conversation, "retry")
        expected = [before[0]["content"], before[1]["content"], "What are the methods?", "A different answer [1]"]
    else:
        status, events = replace(harness, conversation, f"messages/{before[0]['id']}/edit", {"content": "What is the launch date?"})
        expected = ["What is the launch date?", "A different answer [1]"]
    assert status == 200
    done = next(event for event in events if event["type"] == "done")
    after = stored(harness, conversation)
    assert [m["content"] for m in after] == expected
    assert done["message"]["id"] == after[-1]["id"] and after[-1]["status"] == "complete"
    assert events[0]["type"] == "accepted" and events[0]["message_id"] == after[-1]["id"]
    assert events[0]["user_message_id"] == after[-2]["id"]


def test_bh01_retrying_a_failed_answer_replaces_it_even_if_it_fails_again(harness):
    documents = [report(harness)]
    conversation = harness.post("/api/conversations", {"document_ids": [documents[0]["id"]]}).json()["id"]
    harness.fake.fail_chat = "first failure"
    assert harness.ask(conversation, "What is the mass?")[-1]["type"] == "error"
    harness.fake.fail_chat = "second failure"
    status, events = replace(harness, conversation, "retry")
    after = stored(harness, conversation)
    assert status == 200 and events[-1]["type"] == "error" and not events[-1]["kept"]
    assert [m["role"] for m in after] == ["user", "assistant"] and after[1]["status"] == "failed"
    harness.fake.fail_chat = None
    replace(harness, conversation, "retry")
    after = stored(harness, conversation)
    assert [m["status"] for m in after] == ["complete", "complete"]


def _until(test, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


@pytest.mark.parametrize("path", ["retry", "edit"])
def test_bh01_a_dropped_replacement_keeps_the_original_and_frees_the_conversation(live_server, path):
    """Stop, a closed tab or a reload: the connection goes while the new answer is being written."""
    base, fake = live_server
    with httpx.Client(base_url=base, headers=HEADERS, timeout=30) as client:
        data = pdf_bytes("Mass is 722 kilograms at the start of the mission.")
        document = client.post("/api/documents", content=data,
                               headers={"Content-Type": "application/pdf", "X-Filename": "a.pdf"}).json()["document"]
        _until(lambda: client.get(f"/api/documents/{document['id']}").json()["status"] == "ready", 30)
        conversation = client.post("/api/conversations", json={"document_ids": [document["id"]]}).json()["id"]
        client.post(f"/api/conversations/{conversation}/messages", json={"content": "What is the mass?"})
        _until(lambda: client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["status"] == "complete")
        before = client.get(f"/api/conversations/{conversation}").json()["messages"]
        fake.token_delay = 0.2
        fake.answer = "slow " * 80
        target = "retry" if path == "retry" else f"messages/{before[0]['id']}/edit"
        with client.stream("POST", f"/api/conversations/{conversation}/{target}", json={"content": "What else?"}) as response:
            lines = response.iter_lines()
            for line in lines:
                if json.loads(line)["type"] == "delta":
                    # While it is being written the original is still what is stored.
                    assert client.get(f"/api/conversations/{conversation}").json()["messages"] == before
                    # A second replacement, or a new question, cannot run over this one.
                    second = client.post(f"/api/conversations/{conversation}/retry", json={})
                    assert second.status_code == 409 and second.json()["error"]["code"] == "conversation_busy"
                    third = client.post(f"/api/conversations/{conversation}/messages", json={"content": "Another?"})
                    assert third.status_code == 409
                    break
        _until(lambda: fake.cancelled_streams >= 1)
        assert client.get(f"/api/conversations/{conversation}").json()["messages"] == before
        fake.token_delay, fake.answer = 0.0, None

        def accepted():
            return client.post(f"/api/conversations/{conversation}/retry", json={}).status_code == 200

        _until(accepted)  # the slot and the conversation were released
        assert len(client.get(f"/api/conversations/{conversation}").json()["messages"]) == 2


SERVE = """
import sys
from pathlib import Path
import uvicorn
from backend.product.config import AppConfig
from backend.product.server import create_app
root, ollama, port = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
config = AppConfig.from_environment({}, library_dir=root / "library", state_dir=root / "state", temp_dir=root / "tmp",
                                    frontend_dist=root / "dist", ollama_url=ollama, port=port)
uvicorn.run(create_app(config), host="127.0.0.1", port=port, log_level="error")
"""


@contextmanager
def server_process(root, ollama_url):
    """The app in its own process, so it can be killed the way a crash or a power cut would end it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen([sys.executable, "-c", SERVE, str(root), ollama_url, str(port)],
                               cwd=Path(__file__).resolve().parents[2])
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=HEADERS, timeout=30) as client:
            def up():
                try:
                    return client.get("/api/health").status_code == 200
                except httpx.TransportError:
                    return False
            _until(up, 40)
            yield process, client
    finally:
        process.kill()
        process.wait(20)


def test_bh01_a_killed_server_during_a_replacement_leaves_the_original(tmp_path):
    with running_fake_ollama() as (fake, ollama_url):
        with server_process(tmp_path, ollama_url) as (process, client):
            data = pdf_bytes("Mass is 722 kilograms at the start of the mission.")
            document = client.post("/api/documents", content=data,
                                   headers={"Content-Type": "application/pdf", "X-Filename": "a.pdf"}).json()["document"]
            _until(lambda: client.get(f"/api/documents/{document['id']}").json()["status"] == "ready", 40)
            conversation = client.post("/api/conversations", json={"document_ids": [document["id"]]}).json()["id"]
            client.post(f"/api/conversations/{conversation}/messages", json={"content": "What is the mass?"})
            _until(lambda: client.get(f"/api/conversations/{conversation}").json()["messages"][-1]["status"] == "complete")
            before = client.get(f"/api/conversations/{conversation}").json()["messages"]
            fake.token_delay, fake.answer = 0.2, "slow " * 80
            with client.stream("POST", f"/api/conversations/{conversation}/retry", json={}) as response:
                for line in response.iter_lines():
                    if json.loads(line)["type"] == "delta":
                        process.kill()
                        process.wait(20)
                        break
        with server_process(tmp_path, ollama_url) as (_process, client):
            assert client.get(f"/api/conversations/{conversation}").json()["messages"] == before


def test_bh01_a_replacement_never_deletes_a_question_asked_meanwhile(harness):
    """Rows added to the conversation while a replacement is written (another process) are not swept away."""
    conversation, _ = conversation_with_answer(harness)
    before = stored(harness, conversation)
    chat = harness.app.app_state.services.chat
    original = chat._respond
    added = threading.Event()

    async def meanwhile(*args, **kwargs):
        with harness.app.app_state.services.db.transaction() as conn:
            chat._insert_message(conn, conversation, "user", "Asked elsewhere", "complete")
        added.set()
        async for event in original(*args, **kwargs):
            yield event

    chat._respond = meanwhile
    try:
        status, events = replace(harness, conversation, "retry")
    finally:
        chat._respond = original
    assert added.is_set() and status == 200 and events[-1]["type"] == "error" and events[-1]["kept"]
    assert [m["content"] for m in stored(harness, conversation)] == [*(m["content"] for m in before), "Asked elsewhere"]
